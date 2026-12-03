"""Scheduled refresh: runs saved queries on their schedule and dashboards on their auto-refresh,
stores the latest result, then checks the query's alerts. Started by `manage.py run_scheduler`.

Safety: a job is claimed by moving its next_run_at forward inside a row lock (skip_locked), so two
schedulers never run the same job. Heavy queries run only when approved (the same check as a person
running it); otherwise the schedule pauses with a visible reason. Parameters use their defaults.
"""
import hashlib
import json
import logging
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

log = logging.getLogger("dash.scheduler")
INTERVALS = {"15m": 15, "30m": 30, "1h": 60}
BATCH = 20
_pool = None
_busy = set()
_busy_lock = threading.Lock()


# ---------------------------------------------------------------- when
def next_run(schedule, at_time=None, day=None, after=None):
    """Next run time (aware, UTC-based) after `after` for a schedule, or None when off."""
    after = after or timezone.now()
    if schedule in INTERVALS:
        step = INTERVALS[schedule]
        local = timezone.localtime(after).replace(second=0, microsecond=0)
        minutes = local.hour * 60 + local.minute
        nxt = (minutes // step + 1) * step                  # on the clock: :00, :15, :30 …
        return local.replace(hour=0, minute=0) + timedelta(minutes=nxt)
    if schedule in ("daily", "weekly"):
        at_time = at_time or datetime.strptime("08:00", "%H:%M").time()
        local = timezone.localtime(after)
        cand = local.replace(hour=at_time.hour, minute=at_time.minute, second=0, microsecond=0)
        if schedule == "daily":
            return cand if cand > local else cand + timedelta(days=1)
        day = 0 if day is None else int(day)
        cand += timedelta(days=(day - cand.weekday()) % 7)
        return cand if cand > local else cand + timedelta(days=7)
    return None


def query_next(q, after=None):
    return next_run(q.schedule, q.schedule_time, q.schedule_day, after)


def board_next(board, after=None):
    if not board.auto_refresh:
        return None
    return (after or timezone.now()) + timedelta(seconds=board.auto_refresh)


# ---------------------------------------------------------------- stored results
def values_key(shown):
    return hashlib.sha1(json.dumps(shown, sort_keys=True).encode()).hexdigest()[:10] if shown else "-"


def store(query, shown, data, duration_ms):
    from .models import QueryResult
    raw = json.dumps({"columns": data["columns"], "rows": data["rows"]}).encode()
    if len(raw) > settings.RESULT_STORE_MAX_MB * 1024 * 1024:
        return None
    blob = zlib.compress(raw, 6)
    obj, _ = QueryResult.objects.update_or_create(
        query=query, params_key=values_key(shown),
        defaults={"fingerprint": query.fingerprint, "data": blob, "row_count": data["row_count"], "bytes": len(raw),
                  "duration_ms": duration_ms, "ran_at": timezone.now()})
    return obj


def stored(query, shown, max_age_seconds):
    """The stored result (dict like runner.run returns) if it is for this SQL and fresh enough."""
    from .models import QueryResult
    if not max_age_seconds:
        return None
    r = QueryResult.objects.filter(query=query, params_key=values_key(shown), fingerprint=query.fingerprint).first()
    if r is None or (timezone.now() - r.ran_at).total_seconds() > max_age_seconds:
        return None
    data = json.loads(zlib.decompress(bytes(r.data)))
    return {**data, "row_count": r.row_count, "has_result": bool(data["columns"]), "limited": False,
            "fetched_at": r.ran_at.isoformat(), "stored": True}


def freshness(query):
    """How old a stored result may be when shown: twice the shortest refresh interval that covers this
    query (its own schedule or a dashboard's auto-refresh). None: not scheduled, always run live."""
    spans = []
    if query.schedule in INTERVALS:
        spans.append(INTERVALS[query.schedule] * 60)
    elif query.schedule == "daily":
        spans.append(86400)
    elif query.schedule == "weekly":
        spans.append(7 * 86400)
    spans += list(query.widgets.filter(dashboard__auto_refresh__gt=0, dashboard__archived_at__isnull=True)
                  .values_list("dashboard__auto_refresh", flat=True))
    return 2 * min(spans) + 60 if spans else None


# ---------------------------------------------------------------- one run
def refresh_query(query_id, origin="scheduler"):
    """Run one saved query with its default parameters, store the result, check its alerts.
    -> (ok, message)."""
    from . import alerts, approvals, params, runner
    from .models import Query, QueryRun
    q = Query.objects.filter(pk=query_id).first()
    if q is None or q.archived_at:
        return False, "archived"
    bound = params.bind_defaults(q)
    if bound is None:
        return _fail(q, "Paused: give every parameter a default value to schedule this query.")
    verdict, health = approvals.gate(AnonymousUser(), q.sql, q.location, allow_override=False, bound=bound)
    if verdict == approvals.UNAVAILABLE:
        return _fail(q, "Couldn't reach the database; it will try again at the next run.")
    if verdict != approvals.OK:
        return _fail(q, f"Paused: heavy query ({health['label']}) waiting for approval.")
    run = QueryRun(user=None, query=q, database=q.location, sql=q.sql, sql_hash=q.fingerprint, params=bound[2],
                   source=origin)
    start = time.monotonic()
    try:
        data = runner.run(bound[0], q.location or None, args=bound[1])
        run.rows = data["row_count"]
    except runner.QueryError as e:
        run.ok, run.error = False, str(e)
        run.duration_ms = int((time.monotonic() - start) * 1000)
        run.save()
        alerts.check_failed(q, str(e))
        return _fail(q, f"Last run failed: {e}"[:300])
    run.duration_ms = int((time.monotonic() - start) * 1000)
    run.save()
    store(q, bound[2], data, run.duration_ms)
    if q.schedule_error:
        Query.objects.filter(pk=q.pk).update(schedule_error="")
    alerts.check_all(q, data)
    return True, f"{data['row_count']} rows"


def _fail(q, message):
    from .models import Query
    Query.objects.filter(pk=q.pk).update(schedule_error=message[:300])
    log.warning("scheduled query #%s: %s", q.pk, message)
    return False, message


def _job(kind, pk):
    close_old_connections()
    try:
        if kind == "query":
            refresh_query(pk)
        else:
            from .models import Dashboard
            board = Dashboard.objects.filter(pk=pk, archived_at__isnull=True).first()
            if board:
                for qid in set(board.widgets.filter(query__isnull=False).values_list("query_id", flat=True)):
                    refresh_query(qid, origin="dashboard")
    except Exception:                                     # noqa: BLE001 - one bad job never stops the scheduler
        log.exception("scheduled %s #%s failed", kind, pk)
    finally:
        with _busy_lock:
            _busy.discard((kind, pk))
        connection.close()


# ---------------------------------------------------------------- picking due jobs
def claim(now=None):
    """Due jobs, each claimed by moving next_run_at forward (row-locked, skip_locked)."""
    from .models import Dashboard, Query
    now = now or timezone.now()
    jobs = []
    with transaction.atomic():
        for q in (Query.objects.select_for_update(skip_locked=True)
                  .filter(next_run_at__lte=now, archived_at__isnull=True).exclude(schedule="")[:BATCH]):
            q.next_run_at = query_next(q, now)
            q.save(update_fields=["next_run_at"])
            jobs.append(("query", q.pk))
        for b in (Dashboard.objects.select_for_update(skip_locked=True)
                  .filter(next_run_at__lte=now, archived_at__isnull=True, auto_refresh__gt=0)[:BATCH]):
            b.next_run_at = board_next(b, now)
            b.save(update_fields=["next_run_at"])
            jobs.append(("board", b.pk))
    return jobs


def tick():
    """One scheduler beat: hand due jobs to the worker threads. -> number started."""
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=settings.SCHEDULER_CONCURRENCY, thread_name_prefix="sd-sched")
    started = 0
    for job in claim():
        with _busy_lock:
            if job in _busy:
                continue
            _busy.add(job)
        _pool.submit(_job, *job)
        started += 1
    return started


def shutdown():
    if _pool is not None:
        _pool.shutdown(wait=True, cancel_futures=True)
