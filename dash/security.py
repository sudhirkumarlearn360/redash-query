"""Production plumbing: load-balancer health check, security headers, real client IP behind the ALB."""
import secrets
import ipaddress
import logging

from django.conf import settings
from django.views.debug import SafeExceptionReporterFilter
from django.http import JsonResponse

log = logging.getLogger(__name__)
HEALTH_PATHS = ("/healthz", "/healthz/")


class HealthCheckMiddleware:
    """GET /healthz -> 200 {"ok": true} when the app database and cache work, else 503.
    Runs first, so the ALB (which probes by IP address) isn't rejected by ALLOWED_HOSTS or the
    https redirect. Needs no sign-in and reveals nothing beyond ok / not ok."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path in HEALTH_PATHS and request.method in ("GET", "HEAD"):
            return health_response()
        return self.get_response(request)


def health_checks():
    from django.core.cache import cache
    from django.db import connection
    checks = {}
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
            c.fetchone()
        checks["database"] = "ok"
    except Exception as e:                       # noqa: BLE001 - any failure means unhealthy
        log.error("health check: database failed: %s", e)
        checks["database"] = "error"
    try:
        cache.set("sd:healthz", "1", 30)
        checks["cache"] = "ok" if cache.get("sd:healthz") == "1" else "error"
    except Exception as e:                       # noqa: BLE001
        log.error("health check: cache failed: %s", e)
        checks["cache"] = "error"
    return checks


def health_response():
    checks = health_checks()
    ok = all(v == "ok" for v in checks.values())
    resp = JsonResponse({"ok": ok, **checks}, status=200 if ok else 503)
    resp["Cache-Control"] = "no-store"
    return resp


def content_security_policy(frame_ancestors="'none'", nonce=""):
    # Scripts: our own files, plus inline <script> blocks carrying this response's random nonce.
    # No 'unsafe-inline': an injected <script>, on*= handler or javascript: URL can't run.
    return "; ".join([
        "default-src 'self'",
        "script-src 'self'" + (f" 'nonce-{nonce}'" if nonce else ""),
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self' https://accounts.google.com",
        f"frame-ancestors {frame_ancestors}",
    ])


class SecurityHeadersMiddleware:
    """CSP and Permissions-Policy on every response. Embed pages opt in to being framed by the sites
    listed in EMBED_ALLOWED_ORIGINS (set `response.embed_allowed = True`)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(18)     # templates: <script nonce="{{ request.csp_nonce }}">
        response = self.get_response(request)
        if getattr(response, "embed_allowed", False) and settings.EMBED_ALLOWED_ORIGINS:
            response["Content-Security-Policy"] = content_security_policy(
                " ".join(["'self'"] + settings.EMBED_ALLOWED_ORIGINS), request.csp_nonce)
            response.xframe_options_exempt = True
        elif "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = content_security_policy(nonce=request.csp_nonce)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        return response


def client_ip(request):
    """The visitor's IP. Behind the ALB the last TRUSTED_PROXY_HOPS entries of X-Forwarded-For were
    added by our own proxies, so the client is the entry just before them; anything earlier could
    be forged by the client."""
    hops = settings.TRUSTED_PROXY_HOPS
    if hops > 0:
        parts = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
        if len(parts) >= hops:
            candidate = parts[-hops]
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    return request.META.get("REMOTE_ADDR") or None


class SafeErrorReportFilter(SafeExceptionReporterFilter):
    """Error reports (ADMINS emails): keep the traceback, drop what could hijack a session or leak a
    password: every cookie and every frame's local variables. POST fields are hidden too."""

    def get_safe_cookies(self, request):
        return {k: self.cleansed_substitute for k in getattr(request, "COOKIES", {})}

    def get_traceback_frame_variables(self, request, tb_frame):
        return []

    def get_post_parameters(self, request):
        post = getattr(request, "POST", {}) if request is not None else {}
        return {k: self.cleansed_substitute for k in post}
