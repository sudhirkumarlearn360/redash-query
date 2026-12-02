from django.core.exceptions import ImproperlyConfigured
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env(path):
    """Load KEY=VALUE lines from .env into os.environ. Real env vars win; within the file a
    later line overrides an earlier one (like python-dotenv)."""
    if not path.exists():
        return
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    for key, value in values.items():
        os.environ.setdefault(key, value)


_load_env(BASE_DIR / ".env")
env = os.environ.get

SECRET_KEY = env("SECRET_KEY") or "dev-only-change-me"
DEBUG = env("DEBUG", "1") == "1"
ALLOWED_HOSTS = [h.strip() for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
ROOT_URLCONF = "urls"
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "dash",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "dash.context.nav",
    ]},
}]
# App's own data (saved queries, history) lives in SQLite; queries run against MySQL below.
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / env("APP_DB_FILE", "app.sqlite3")}}
# File cache: shared by all server processes, no extra service needed.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
                      "LOCATION": BASE_DIR / ".cache"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "static/"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
USE_TZ = True
TIME_ZONE = env("TIME_ZONE", "Asia/Kolkata")

# Target MySQL to query. Use a read-only user outside local testing.
TARGET_DB = {
    "host": env("MYSQL_HOST", "127.0.0.1"),
    "port": int(env("MYSQL_PORT", "3306")),
    "user": env("MYSQL_USER", "root"),
    "password": env("MYSQL_PASSWORD", ""),
    "database": env("MYSQL_DB") or None,
}
# Optional: only these databases appear in the sidebar / can be selected (comma-separated).
# Real isolation comes from MySQL grants on MYSQL_USER.
ALLOWED_DATABASES = {d.strip() for d in env("ALLOWED_DATABASES", "").split(",") if d.strip()}
# Results: every row is shown (paged) up to a safety cap; above it the user gets a hint, never a cut table.
LIMIT_ROWS = int(env("LIMIT_ROWS", env("MAX_ROWS", "1000")))        # the optional "Limit N" tick box
MAX_RESULT_ROWS = int(env("MAX_RESULT_ROWS", "100000"))             # browser safety cap (rows)
MAX_RESULT_MB = int(env("MAX_RESULT_MB", "50"))                     # browser safety cap (size)
RESULT_HINT_ROWS = int(env("RESULT_HINT_ROWS", "10000"))            # "large result" hint above this
RESULT_CACHE_MAX_MB = int(env("RESULT_CACHE_MAX_MB", "5"))          # bigger dashboard results aren't cached
DOWNLOAD_TIMEOUT_MS = int(env("DOWNLOAD_TIMEOUT_MS", "300000"))      # downloads may run longer than the editor
DOWNLOAD_MAX_MB = int(env("DOWNLOAD_MAX_MB", "1024"))                # biggest file we build for a download
DOWNLOAD_CONCURRENCY = int(env("DOWNLOAD_CONCURRENCY", "2"))         # downloads running at once, per user
DOWNLOAD_RATE_PER_HOUR = int(env("DOWNLOAD_RATE_PER_HOUR", "60"))    # downloads per user per hour
MAX_SQL_CHARS = int(env("MAX_SQL_CHARS", "100000"))
QUERY_TIMEOUT_MS = int(env("QUERY_TIMEOUT_MS", "30000"))
SCHEMA_CACHE_SECONDS = int(env("SCHEMA_CACHE_SECONDS", "600"))
SCHEMA_CHECK_SECONDS = int(env("SCHEMA_CHECK_SECONDS", "30"))  # how soon new tables/databases show up
RESULT_CACHE_SECONDS = int(env("RESULT_CACHE_SECONDS", "300"))
# Health check: estimated rows MySQL must read before a query counts as slow / dangerous.
HEALTH_WARN_ROWS = int(env("HEALTH_WARN_ROWS", "1000000"))
HEALTH_DANGER_ROWS = int(env("HEALTH_DANGER_ROWS", "20000000"))
# Heavy queries need an approver's OK before they run: "slow" (Slow + Will choke) or "choke" (Will choke only)
APPROVAL_LEVEL = env("APPROVAL_LEVEL", "slow").strip().lower()
if APPROVAL_LEVEL not in ("slow", "choke"):
    raise ImproperlyConfigured("APPROVAL_LEVEL must be 'slow' or 'choke'")
# Claude AI advisor (optional: empty key = AI off, built-in checks still work).
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", "")
AI_MODEL = env("AI_MODEL", "claude-opus-5-5")
AI_EFFORT = env("AI_EFFORT", "medium")
AI_DAILY_LIMIT = int(env("AI_DAILY_LIMIT", "50"))
AI_TIMEOUT = float(env("AI_TIMEOUT", "90"))
AI_CACHE_HOURS = int(env("AI_CACHE_HOURS", "24"))
