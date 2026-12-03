"""Demo data for trying every feature locally (development only).

    python manage.py seed_demo            # creates MySQL database `simpledash_demo` + demo queries/dashboard
    python manage.py seed_demo --reset    # archive the old demo objects and build them again

It writes a small `orders` table into a NEW database `simpledash_demo` on the Default data source, so
the MySQL login in .env needs CREATE/INSERT rights there (local root is fine). It refuses to run when
ENVIRONMENT=production.
"""
import random
from datetime import timedelta

import pymysql
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

DB = "simpledash_demo"
CITIES = ["Delhi", "Mumbai", "Pune", "Bengaluru", "Kolkata", "Chennai"]
STATUSES = [("paid", 70), ("refunded", 8), ("pending", 15), ("cancelled", 7)]


class Command(BaseCommand):
    help = "Create demo data (MySQL table, queries, dashboard, schedule, alert, snippet). Development only."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="archive old demo objects and rebuild")
        parser.add_argument("--rows", type=int, default=20000)

    def handle(self, *args, reset, rows, **opts):
        if settings.PRODUCTION:
            raise CommandError("seed_demo is for development only.")
        from dash import audit, roles, scheduler, versions
        from dash.models import Alert, Dashboard, Query, Snippet, Widget
        owner = roles.current_owner()
        if owner is None:
            raise CommandError("Set an Owner first: manage.py sso_set_owner you@company.com")
        if Dashboard.objects.filter(name="Demo: Sales", archived_at__isnull=True).exists() and not reset:
            self.stdout.write("Demo already exists (use --reset to rebuild).")
            return
        with audit.acting(label="system:seed_demo", source="command"):
            if reset:
                now = timezone.now()
                Dashboard.objects.filter(name="Demo: Sales").update(archived_at=now)
                Query.objects.filter(name__startswith="Demo: ").update(archived_at=now, schedule="", next_run_at=None)
                Alert.objects.filter(name__startswith="Demo: ").update(active=False)
            self._table(rows)
            q = {}
            specs_period = [{"name": "period", "type": "daterange", "label": "Period", "default": "last_30_days"}]
            definitions = [
                ("daily", "Demo: Revenue per day", "SELECT DATE(created_at) AS day, ROUND(SUM(amount)) AS revenue,\n"
                 "       COUNT(*) AS orders\nFROM orders\nWHERE status = 'paid'\n  AND created_at >= {{ period.start }}\n"
                 "  AND created_at < {{ period.end }} + INTERVAL 1 DAY\nGROUP BY day\nORDER BY day", specs_period,
                 "area", "day", "revenue", ""),
                ("city", "Demo: Revenue by city and status", "SELECT city, status, ROUND(SUM(amount)) AS revenue\nFROM orders\n"
                 "WHERE created_at >= {{ period.start }} AND created_at < {{ period.end }} + INTERVAL 1 DAY\n"
                 "GROUP BY city, status", specs_period, "stacked", "city", "revenue", "status"),
                ("pivot", "Demo: Orders by city (pivot)", "SELECT city, status, COUNT(*) AS orders\nFROM orders\n"
                 "GROUP BY city, status", [], "pivot", "city", "orders", "status"),
                ("today", "Demo: Paid orders, today vs yesterday", "SELECT DATE(created_at) AS day, COUNT(*) AS orders\n"
                 "FROM orders\nWHERE status = 'paid' AND created_at >= CURDATE() - INTERVAL 1 DAY\nGROUP BY day\n"
                 "ORDER BY day DESC", [], "counter", "day", "orders", ""),
                ("one_city", "Demo: One city", "SELECT status, COUNT(*) AS orders, ROUND(SUM(amount)) AS revenue\n"
                 "FROM orders\nWHERE city = {{ city }}\nGROUP BY status",
                 [{"name": "city", "type": "dropdown", "label": "City", "options": CITIES, "default": "Pune"}],
                 "bar", "status", "orders, revenue", ""),
            ]
            for key, name, sql, specs, chart, x, y, group in definitions:
                obj = Query.objects.create(name=name, owner=owner, database=DB, sql=sql, params=specs, chart=chart,
                                           x_col=x, y_col=y, group_col=group)
                obj.tags.set([])
                versions.record(obj, owner, note="demo")
                q[key] = obj
            q["today"].schedule = "1h"
            q["today"].next_run_at = scheduler.query_next(q["today"])
            q["today"].save(update_fields=["schedule", "next_run_at"])
            board = Dashboard.objects.create(name="Demo: Sales", owner=owner, published=True, auto_refresh=900,
                                             description="Demo data from seed_demo",
                                             filters=[{"name": "period", "label": "Period"}])
            board.next_run_at = scheduler.board_next(board)
            board.save(update_fields=["next_run_at"])
            Widget.objects.create(dashboard=board, kind="text", width=6, position=0, title="",
                                  text="## Sales demo\nPick a **Period** at the top: every widget that uses it follows. "
                                       "Data comes from the `simpledash_demo.orders` table made by `seed_demo`.")
            for pos, (key, width) in enumerate([("today", 2), ("daily", 4), ("city", 3), ("pivot", 3), ("one_city", 6)], 1):
                Widget.objects.create(dashboard=board, query=q[key], width=width, position=pos)
            Alert.objects.create(name="Demo: Few paid orders today", query=q["today"], column="orders", op="lt", value="50",
                                 emails=owner.email or "demo@example.com", owner=owner)
            Snippet.objects.get_or_create(trigger="last_30_days", defaults={
                "description": "created_at in the last 30 days", "author": owner,
                "sql": "created_at >= CURDATE() - INTERVAL 30 DAY"})
        self.stdout.write(self.style.SUCCESS(
            f"Demo ready: dashboard “Demo: Sales” (/dashboards/{board.pk}/), 5 queries, an hourly schedule, an alert "
            "and the snippet last_30_days. Start `manage.py run_scheduler` to see schedules and alerts work."))

    def _table(self, rows):
        cfg = dict(settings.TARGET_DB)
        cfg.pop("database", None)
        try:
            conn = pymysql.connect(**cfg, connect_timeout=5, charset="utf8mb4", autocommit=True)
        except pymysql.MySQLError as e:
            raise CommandError(f"Can't connect to the Default data source: {e}")
        rnd = random.Random(42)
        statuses = [s for s, w in STATUSES for _ in range(w)]
        start = timezone.localtime() - timedelta(days=90)
        try:
            with conn.cursor() as c:
                c.execute(f"CREATE DATABASE IF NOT EXISTS `{DB}` CHARACTER SET utf8mb4")
                c.execute(f"DROP TABLE IF EXISTS `{DB}`.orders")
                c.execute(f"""CREATE TABLE `{DB}`.orders (
                    id INT AUTO_INCREMENT PRIMARY KEY, created_at DATETIME NOT NULL, city VARCHAR(40) NOT NULL,
                    status VARCHAR(20) NOT NULL, amount DECIMAL(10,2) NOT NULL,
                    KEY idx_created (created_at), KEY idx_city (city))""")
                batch = []
                for _ in range(rows):
                    when = start + timedelta(seconds=rnd.randint(0, 90 * 86400))
                    batch.append((when.replace(tzinfo=None), rnd.choice(CITIES), rnd.choice(statuses),
                                  round(rnd.uniform(199, 4999), 2)))
                    if len(batch) == 2000:
                        c.executemany(f"INSERT INTO `{DB}`.orders (created_at, city, status, amount) VALUES (%s,%s,%s,%s)", batch)
                        batch = []
                if batch:
                    c.executemany(f"INSERT INTO `{DB}`.orders (created_at, city, status, amount) VALUES (%s,%s,%s,%s)", batch)
        except pymysql.MySQLError as e:
            raise CommandError(f"Couldn't create the demo table (does the .env MySQL login have CREATE rights?): {e}")
        finally:
            conn.close()
        self.stdout.write(f"Created {DB}.orders with {rows:,} rows.")


