"""Check that this installation works: run it locally and after every deploy.

    python manage.py doctor            # exit code 1 if anything is broken
"""
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

OK, WARN, FAIL = "ok", "warn", "FAIL"
MARK = {OK: "✓", WARN: "!", FAIL: "✗"}


class Command(BaseCommand):
    help = "Check the app database, cache, data sources, sign-in, email, scheduler and static files."

    def handle(self, *args, **opts):
        self.results = []
        self.out = lambda status, name, detail="": self.results.append((status, name, detail))
        for check in (self.mode, self.app_db, self.migrations, self.cache, self.static, self.sign_in,
                      self.owner, self.data_sources, self.email, self.scheduler):
            try:
                check()
            except Exception as e:                       # noqa: BLE001 - report, don't crash
                self.out(FAIL, check.__name__, f"{e.__class__.__name__}: {e}")
        for status, name, detail in self.results:
            style = {OK: self.style.SUCCESS, WARN: self.style.WARNING, FAIL: self.style.ERROR}[status]
            self.stdout.write(style(f"{MARK[status]} {name:<16}") + f" {detail}")
        fails = sum(1 for r in self.results if r[0] == FAIL)
        warns = sum(1 for r in self.results if r[0] == WARN)
        self.stdout.write(f"\n{fails} problem(s), {warns} warning(s).")
        if fails:
            raise SystemExit(1)

    def mode(self):
        detail = f"ENVIRONMENT={settings.ENVIRONMENT}, DEBUG={'on' if settings.DEBUG else 'off'}, SITE_URL={settings.SITE_URL}"
        self.out(WARN if settings.PRODUCTION and settings.DEBUG else OK, "mode", detail)

    def app_db(self):
        from django.db import connection
        engine = connection.vendor
        start = time.monotonic()
        with connection.cursor() as c:
            c.execute("SELECT 1")
        ms = int((time.monotonic() - start) * 1000)
        name = settings.DATABASES["default"]["NAME"]
        if engine == "sqlite" and settings.PRODUCTION:
            self.out(FAIL, "app database", "SQLite in production")
        else:
            self.out(OK, "app database", f"{engine} {name} ({ms} ms)")

    def migrations(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        if pending:
            self.out(FAIL, "migrations", f"{len(pending)} not applied: run `manage.py migrate`")
        else:
            self.out(OK, "migrations", "all applied")

    def cache(self):
        from django.core.cache import cache
        backend = settings.CACHES["default"]["BACKEND"].rsplit(".", 1)[-1]
        cache.set("sd:doctor", "1", 10)
        if cache.get("sd:doctor") != "1":
            self.out(FAIL, "cache", f"{backend}: write/read failed")
        elif settings.PRODUCTION and "Redis" not in backend:
            self.out(WARN, "cache", f"{backend}: use Redis in production")
        else:
            self.out(OK, "cache", backend)

    def static(self):
        if not settings.PRODUCTION:
            self.out(OK, "static files", "served by runserver (development)")
            return
        manifest = Path(settings.STATIC_ROOT) / "staticfiles.json"
        if manifest.exists():
            self.out(OK, "static files", f"collected in {settings.STATIC_ROOT}")
        else:
            self.out(FAIL, "static files", "run `manage.py collectstatic --noinput`")

    def sign_in(self):
        if settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET:
            self.out(OK, "Google sign-in", f"domains: {', '.join(settings.SSO_ALLOWED_DOMAINS)}; redirect URI "
                                            f"{settings.SITE_URL}/login/google/callback/")
        else:
            self.out(FAIL if settings.PRODUCTION else WARN, "Google sign-in",
                     "not set up: only `manage.py sso_login_link` can sign people in")

    def owner(self):
        from dash import roles
        owner = roles.current_owner()
        if owner:
            self.out(OK, "owner", owner.email or owner.username)
        else:
            self.out(FAIL, "owner", "no Owner yet: run `manage.py sso_set_owner you@company.com`")

    def data_sources(self):
        from dash import datasources
        sources = datasources.active_sources()
        if not sources:
            self.out(FAIL, "data sources", "none active: add one in Admin > Data sources")
            return
        for source in sources:
            try:
                start = time.monotonic()
                info = datasources.test_connection(source)
                ms = int((time.monotonic() - start) * 1000)
                status = WARN if info.get("warning") else OK
                self.out(status, f"source: {source.name}"[:16],
                         f"{info['version']}, {info['databases']} databases ({ms} ms)"
                         + (f" - {info['warning']}" if info.get("warning") else ""))
            except Exception as e:                       # noqa: BLE001
                self.out(FAIL, f"source: {source.name}"[:16], str(e))

    def email(self):
        if settings.EMAIL_HOST:
            self.out(OK, "email", f"SMTP {settings.EMAIL_HOST}:{settings.EMAIL_PORT} from {settings.DEFAULT_FROM_EMAIL}")
        else:
            self.out(WARN, "email", "EMAIL_HOST empty: alert emails are only printed to the log")

    def scheduler(self):
        from django.core.cache import cache
        beat = cache.get("sd:scheduler:heartbeat")
        if beat and time.time() - beat < 3 * settings.SCHEDULER_TICK_SECONDS:
            self.out(OK, "scheduler", f"running (last tick {int(time.time() - beat)} s ago)")
        else:
            self.out(WARN, "scheduler", "not running: scheduled refresh and alerts are paused "
                                        "(start `manage.py run_scheduler` / the scheduler service)")
