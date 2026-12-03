"""Simple Dash settings. Everything comes from `.env` (or real environment variables, which win).

ENVIRONMENT=development (default): works out of the box on a laptop - SQLite, file cache, runserver.
ENVIRONMENT=production: refuses to start unless it is safe - MySQL app database, Redis cache,
DEBUG off, a real SECRET_KEY, https SITE_URL, Google sign-in configured. See deploy/aws/README.md.
"""
import os
import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent


def _parse_env_value(raw):
    """'value', "value", value  # comment  ->  value"""
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        quote = raw[0]
        end = raw.find(quote, 1)
        return raw[1:end] if end > 0 else raw[1:]
    return re.split(r"\s+#", raw, maxsplit=1)[0].strip()


def _load_env(path):
    """Load KEY=VALUE lines from .env into os.environ. Real env vars win; within the file a
    later line overrides an earlier one (like python-dotenv). Inline `# comments` are ignored."""
    if not path.exists():
        return
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        values[key] = _parse_env_value(value)
    for key, value in values.items():
        os.environ.setdefault(key, value)


_load_env(BASE_DIR / ".env")
env = os.environ.get


def env_bool(name, default=False):
    """1/true/yes/on or 0/false/no/off (empty = default). Anything else is an error, so a typo like
    `SECURE_SSL_REDIRECT=1#on` or `EMAIL_USE_TLS=y` can't quietly switch a protection off."""
    value = str(env(name, "") or "").strip().lower()
    if not value:
        return bool(default)
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ImproperlyConfigured(f"{name}={value!r}: use 1 or 0")


def env_int(name, default):
    """Empty or missing -> default."""
    value = str(env(name, "") or "").strip()
    return int(value) if value else int(default)


def env_float(name, default):
    value = str(env(name, "") or "").strip()
    return float(value) if value else float(default)


def env_list(name, default=""):
    return [x.strip() for x in env(name, default).split(",") if x.strip()]


ENVIRONMENT = env("ENVIRONMENT", "development").strip().lower()
if ENVIRONMENT not in ("development", "production"):
    raise ImproperlyConfigured("ENVIRONMENT must be 'development' or 'production'")
PRODUCTION = ENVIRONMENT == "production"

PLACEHOLDER_SECRETS = {"", "dev-only-change-me", "change-me", "changeme"}
SECRET_KEY = env("SECRET_KEY", "").strip() or "dev-only-change-me"
DEBUG = env_bool("DEBUG", default=not PRODUCTION)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
ROOT_URLCONF = "urls"
WSGI_APPLICATION = "wsgi.application"
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "dash",
]
MIDDLEWARE = [
    "dash.security.HealthCheckMiddleware",          # first: the load balancer probes by IP, before host checks
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "dash.security.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "dash.sso.SignedOutMiddleware",
    "dash.audit.AuditContextMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "dash.context.nav",
    ], "builtins": ["dash.templatetags.dash_extras"]},
}]

# ---------------------------------------------------------------- app database (Simple Dash's own data)
# Saved queries, dashboards, people and logs. Not the MySQL you query (that's the data sources).
APP_DB = {k: env(f"APP_DB_{k}", "").strip() for k in ("HOST", "PORT", "NAME", "USER", "PASSWORD")}
APP_DB_IS_MYSQL = bool(APP_DB["NAME"] and APP_DB["USER"])
if APP_DB_IS_MYSQL:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.mysql",
        "HOST": APP_DB["HOST"] or "127.0.0.1", "PORT": APP_DB["PORT"] or "3306",
        "NAME": APP_DB["NAME"], "USER": APP_DB["USER"], "PASSWORD": APP_DB["PASSWORD"],
        "CONN_MAX_AGE": env_int("APP_DB_CONN_MAX_AGE", 60), "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"charset": "utf8mb4", "isolation_level": "read committed",
                    "init_command": "SET sql_mode='STRICT_TRANS_TABLES,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO'",
                    "connect_timeout": 10},
        "TEST": {"CHARSET": "utf8mb4", "COLLATION": "utf8mb4_unicode_ci"},
    }}
else:   # development only (production refuses below)
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / env("APP_DB_FILE", "app.sqlite3"),
        "OPTIONS": {"timeout": 20, "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;"},
    }}

# ---------------------------------------------------------------- cache (shared by all workers)
REDIS_URL = env("REDIS_URL", "").strip()
if REDIS_URL:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL,
                          "KEY_PREFIX": env("CACHE_PREFIX", "sd"), "TIMEOUT": 300}}
else:   # development: a folder shared by runserver processes
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
                          "LOCATION": env("CACHE_DIR", "") or BASE_DIR / ".cache", "OPTIONS": {"MAX_ENTRIES": 5000}}}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------- static files (whitenoise)
STATIC_URL = "static/"
STATIC_ROOT = Path(env("STATIC_ROOT", str(BASE_DIR / "staticfiles")))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # production: hashed, compressed files cached for a year; development: served straight from the apps
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage" if PRODUCTION
                    else "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
WHITENOISE_MAX_AGE = 31536000 if PRODUCTION else 0

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
USE_TZ = True
TIME_ZONE = env("TIME_ZONE", "Asia/Kolkata")

# ---------------------------------------------------------------- the MySQL you query (default data source)
# More data sources can be added in Admin > Data sources; this one becomes "Default".
TARGET_DB = {
    "host": env("MYSQL_HOST", "127.0.0.1"),
    "port": env_int("MYSQL_PORT", 3306),
    "user": env("MYSQL_USER", "root"),
    "password": env("MYSQL_PASSWORD", ""),
    "database": env("MYSQL_DB") or None,
}
# Optional: only these databases appear in the sidebar / can be selected (comma-separated).
# Real isolation comes from MySQL grants on MYSQL_USER.
ALLOWED_DATABASES = set(env_list("ALLOWED_DATABASES"))
# Encrypts data-source passwords stored in the app database (Fernet). Required in production.
DATA_SOURCE_KEY = env("DATA_SOURCE_KEY", "").strip()
# Results: every row is shown (paged) up to a safety cap; above it the user gets a hint, never a cut table.
LIMIT_ROWS = env_int("LIMIT_ROWS", env_int("MAX_ROWS", 1000))        # the optional "Limit N" tick box
MAX_RESULT_ROWS = env_int("MAX_RESULT_ROWS", 100000)             # browser safety cap (rows)
MAX_RESULT_MB = env_int("MAX_RESULT_MB", 50)                     # browser safety cap (size)
RESULT_HINT_ROWS = env_int("RESULT_HINT_ROWS", 10000)            # "large result" hint above this
RESULT_CACHE_MAX_MB = env_int("RESULT_CACHE_MAX_MB", 5)          # bigger dashboard results aren't cached
DOWNLOAD_TIMEOUT_MS = env_int("DOWNLOAD_TIMEOUT_MS", 300000)      # downloads may run longer than the editor
DOWNLOAD_MAX_MB = env_int("DOWNLOAD_MAX_MB", 1024)                # biggest file we build for a download
DOWNLOAD_CONCURRENCY = env_int("DOWNLOAD_CONCURRENCY", 2)         # downloads running at once, per user
RUN_CONCURRENCY = env_int("RUN_CONCURRENCY", 6)                   # queries running at once, per user
DOWNLOAD_RATE_PER_HOUR = env_int("DOWNLOAD_RATE_PER_HOUR", 60)    # downloads per user per hour
DOWNLOAD_TMP_DIR = env("DOWNLOAD_TMP_DIR", "").strip() or None       # on disk, not a RAM /tmp, in production
MAX_SQL_CHARS = env_int("MAX_SQL_CHARS", 100000)
QUERY_TIMEOUT_MS = env_int("QUERY_TIMEOUT_MS", 30000)
SCHEMA_CACHE_SECONDS = env_int("SCHEMA_CACHE_SECONDS", 600)
SCHEMA_CHECK_SECONDS = env_int("SCHEMA_CHECK_SECONDS", 30)  # how soon new tables/databases show up
RESULT_CACHE_SECONDS = env_int("RESULT_CACHE_SECONDS", 300)
# Health check: estimated rows MySQL must read before a query counts as slow / dangerous.
HEALTH_WARN_ROWS = env_int("HEALTH_WARN_ROWS", 1000000)
HEALTH_DANGER_ROWS = env_int("HEALTH_DANGER_ROWS", 20000000)
# Heavy queries need an approver's OK before they run: "slow" (Slow + Will choke) or "choke" (Will choke only)
APPROVAL_LEVEL = env("APPROVAL_LEVEL", "slow").strip().lower()
if APPROVAL_LEVEL not in ("slow", "choke"):
    raise ImproperlyConfigured("APPROVAL_LEVEL must be 'slow' or 'choke'")
# Claude AI advisor (optional: empty key = AI off, built-in checks still work).
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", "")
AI_MODEL = env("AI_MODEL", "claude-opus-5-5")
AI_EFFORT = env("AI_EFFORT", "medium")
AI_DAILY_LIMIT = env_int("AI_DAILY_LIMIT", 50)
AI_TIMEOUT = env_float("AI_TIMEOUT", 90)
AI_CACHE_HOURS = env_int("AI_CACHE_HOURS", 24)

# ---------------------------------------------------------------- sign-in: Google Workspace only
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET", "").strip()
SSO_ALLOWED_DOMAINS = [d.strip().lower().lstrip("@") for d in env("SSO_ALLOWED_DOMAINS", "").split(",") if d.strip()]
SITE_URL = env("SITE_URL", "http://127.0.0.1:8000" if DEBUG else "").strip().rstrip("/")
SESSION_HOURS = env_float("SESSION_HOURS", 12)
LOGIN_LINK_MINUTES = env_int("LOGIN_LINK_MINUTES", 10)

AUTHENTICATION_BACKENDS = ["dash.sso.SSOBackend"]        # refuses passwords; permissions as usual
SESSION_COOKIE_AGE = int(SESSION_HOURS * 3600)
SESSION_COOKIE_SAMESITE = "Lax"                           # Google's redirect back is a top-level GET
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEBUG
CSRF_TRUSTED_ORIGINS = [SITE_URL] if SITE_URL else []
CSRF_FAILURE_VIEW = "dash.sso_views.csrf_failure"

# ---------------------------------------------------------------- behind the AWS load balancer
# ALB terminates HTTPS and sends X-Forwarded-Proto / X-Forwarded-For.
BEHIND_TLS_PROXY = env_bool("BEHIND_TLS_PROXY")
# How many proxies append to X-Forwarded-For in front of Django (ALB = 1; nginx passes it through unchanged).
TRUSTED_PROXY_HOPS = env_int("TRUSTED_PROXY_HOPS", 1 if BEHIND_TLS_PROXY else 0)
if BEHIND_TLS_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = False

# ---------------------------------------------------------------- security headers
SECURE_SSL_REDIRECT = PRODUCTION and env_bool("SECURE_SSL_REDIRECT", default=True)
SECURE_REDIRECT_EXEMPT = [r"^healthz/?$"]
SECURE_HSTS_SECONDS = env_int("HSTS_SECONDS", 31536000 if PRODUCTION else 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("HSTS_INCLUDE_SUBDOMAINS")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# HSTS preload / includeSubDomains are opt-in (they would force every company subdomain onto https).
SILENCED_SYSTEM_CHECKS = ["security.W021"] + ([] if SECURE_HSTS_INCLUDE_SUBDOMAINS else ["security.W005"])
# Sites allowed to show embedded widgets in an <iframe> (e.g. https://intranet.careers360.com).
EMBED_ALLOWED_ORIGINS = env_list("EMBED_ALLOWED_ORIGINS")

# ---------------------------------------------------------------- email (alerts) and scheduler
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = env_int("EMAIL_PORT", 587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", default=True)
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env("EMAIL_FROM", "Simple Dash <noreply@localhost>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
EMAIL_BACKEND = ("django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST
                 else "django.core.mail.backends.console.EmailBackend")
ADMINS = [("Admin", a) for a in env_list("ERROR_EMAILS")]   # optional: emails for server errors
# Error emails/pages never include cookies (session id) or local variables (decrypted passwords).
DEFAULT_EXCEPTION_REPORTER_FILTER = "dash.security.SafeErrorReportFilter"
SCHEDULER_CONCURRENCY = env_int("SCHEDULER_CONCURRENCY", 3)
SCHEDULER_TICK_SECONDS = env_int("SCHEDULER_TICK_SECONDS", 30)
RESULT_STORE_MAX_MB = env_int("RESULT_STORE_MAX_MB", 20)

# ---------------------------------------------------------------- logging: to the console
# journald (systemd) or `docker logs` keep it. Request errors include the traceback.
LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "filters": {"require_debug_false": {"()": "django.utils.log.RequireDebugFalse"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
        "mail_admins": {"class": "django.utils.log.AdminEmailHandler", "level": "ERROR",
                        "filters": ["require_debug_false"]},
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django.request": {"handlers": ["console", "mail_admins"], "level": "ERROR", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "dash": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO"), "propagate": False},
    },
}


# ---------------------------------------------------------------- startup checks
def check_sso(debug, client_id, client_secret, domains, site_url, allowed_hosts):
    """Problems with the sign-in settings (empty list = fine)."""
    from urllib.parse import urlsplit
    from django.http.request import validate_host
    problems = []
    if bool(client_id) != bool(client_secret):
        problems.append("set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET")
    if client_id and not domains:
        problems.append("SSO_ALLOWED_DOMAINS is empty: list the company domains that may sign in")
    if not debug and not client_id:
        problems.append("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are required when DEBUG=0 (Google is the only sign-in)")
    if not site_url:
        if client_id or not debug:
            problems.append("SITE_URL is required (e.g. https://dash.example.com)")
    else:
        parts = urlsplit(site_url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.path not in ("", "/"):
            problems.append("SITE_URL must look like https://dash.example.com (no path)")
        elif not debug and parts.scheme != "https":
            problems.append("SITE_URL must use https when DEBUG=0")
        elif not validate_host(parts.hostname, allowed_hosts):
            problems.append(f"SITE_URL host {parts.hostname!r} is not in ALLOWED_HOSTS")
    return problems


def check_embed_origins(origins):
    """EMBED_ALLOWED_ORIGINS entries must be plain https://host[:port] (no *, no paths, no ';')."""
    pattern = re.compile(r"^https?://[a-z0-9.-]+(:\d{1,5})?$", re.I)
    bad = [o for o in origins if not pattern.match(o)]
    return [f"EMBED_ALLOWED_ORIGINS: {', '.join(bad)} is not like https://intranet.example.com"] if bad else []


def check_production(production, debug, secret_key, app_db_mysql, redis_url, data_source_key, allowed_hosts=()):
    """ENVIRONMENT=production must be safe: no SQLite, no DEBUG, real secrets, shared cache.
    Any setup with DEBUG=0 (it is served to others) needs a real SECRET_KEY too."""
    weak_secret = secret_key in PLACEHOLDER_SECRETS or len(secret_key) < 50
    secret_msg = ("SECRET_KEY must be a random value of 50+ characters "
                  "(python -c \"import secrets;print(secrets.token_urlsafe(50))\")")
    if not production:
        return [secret_msg + " when DEBUG=0"] if not debug and weak_secret else []
    problems = []
    if debug:
        problems.append("DEBUG must be 0")
    if weak_secret:
        problems.append(secret_msg)
    if "*" in allowed_hosts:
        problems.append("ALLOWED_HOSTS must list your domain, not '*'")
    if not app_db_mysql:
        problems.append("set APP_DB_HOST / APP_DB_NAME / APP_DB_USER / APP_DB_PASSWORD: "
                        "SQLite is not used in production")
    if not redis_url:
        problems.append("REDIS_URL is required (e.g. redis://127.0.0.1:6379/0)")
    if len(data_source_key) < 32:
        problems.append("DATA_SOURCE_KEY is required (32+ characters; encrypts data-source passwords)")
    return problems


_problems = (check_production(PRODUCTION, DEBUG, SECRET_KEY, APP_DB_IS_MYSQL, REDIS_URL, DATA_SOURCE_KEY, ALLOWED_HOSTS)
             + check_embed_origins(EMBED_ALLOWED_ORIGINS)
             + check_sso(DEBUG, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, SSO_ALLOWED_DOMAINS, SITE_URL, ALLOWED_HOSTS))
if _problems:
    raise ImproperlyConfigured(f"Settings ({ENVIRONMENT}): " + "; ".join(_problems))
