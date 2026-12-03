"""gunicorn settings shared by deploy/aws (systemd) and deploy/docker.

Long requests are normal here: queries may run QUERY_TIMEOUT_MS (30 s), downloads up to
DOWNLOAD_TIMEOUT_MS (300 s) plus transfer, AI reviews ~90 s. Threads keep other users responsive
while one request waits on MySQL. Keep the ALB idle timeout and nginx proxy_read_timeout >= timeout.
"""
import multiprocessing
import os
import re

from gunicorn.glogging import Logger

bind = os.environ.get("GUNICORN_BIND", "unix:/run/simpledash/gunicorn.sock")
worker_class = "gthread"
workers = int(os.environ.get("WEB_CONCURRENCY", min(2 * multiprocessing.cpu_count() + 1, 9)))
threads = int(os.environ.get("GUNICORN_THREADS", 4))
timeout = int(os.environ.get("GUNICORN_TIMEOUT", 360))
graceful_timeout = 30
keepalive = 75                 # longer than nginx/ALB keep-alive reuse expectations
max_requests = 1000            # recycle workers now and then (guards against slow leaks)
max_requests_jitter = 100
accesslog = "-"                # stdout -> journald / docker logs
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOG_LEVEL", "info")
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")


class RedactingLogger(Logger):
    """Access log lines never contain one-time sign-in tokens (/login/link/<token>/)."""
    TOKEN = re.compile(r"/login/link/[^/\s?]+")

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for key, value in atoms.items():
            if isinstance(value, str) and "/login/link/" in value:
                atoms[key] = self.TOKEN.sub("/login/link/…", value)
        return atoms


logger_class = RedactingLogger
