"""Background scheduler (scheduled refresh and alerts). Runs until stopped (SIGTERM / Ctrl+C).

    python manage.py run_scheduler
"""
import signal
import threading
import time

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run scheduled query refreshes and alerts until stopped."

    def handle(self, *args, **opts):
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        self.stdout.write(f"scheduler: started (tick {settings.SCHEDULER_TICK_SECONDS} s)")
        from dash import scheduler
        while not stop.is_set():
            cache.set("sd:scheduler:heartbeat", time.time(), 10 * settings.SCHEDULER_TICK_SECONDS)
            try:
                scheduler.tick()
            except Exception:                         # noqa: BLE001 - keep running, the error is logged
                import logging
                logging.getLogger("dash.scheduler").exception("scheduler tick failed")
            stop.wait(settings.SCHEDULER_TICK_SECONDS)
        scheduler.shutdown()
        self.stdout.write("scheduler: stopped")
