"""Data sources: the MySQL servers people query.

"Default" reads MYSQL_* from .env at every connection (so deploy scripts and .env stay the single
place for it). Other sources are added in Admin > Data sources; their password is stored encrypted
with DATA_SOURCE_KEY (Fernet). A query's *location* names its source and database, e.g.
"counselqueue" (Default) or "s3::analytics" (source #3) - see models.location().
"""
import re
import base64
import hashlib
import threading
import time

from django.conf import settings
from django.db.models.signals import post_delete, post_save

from .models import DataSource, location, split_location

_lock = threading.Lock()
_memo = {}            # key -> (expires, DataSource): a few seconds, so every call isn't a DB query
MEMO_SECONDS = 10


class SourceError(Exception):
    pass


# ---------------------------------------------------------------- secrets
def _fernet():
    from cryptography.fernet import Fernet
    secret = settings.DATA_SOURCE_KEY or settings.SECRET_KEY       # development falls back to SECRET_KEY
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"simple-dash-ds:{secret}".encode()).digest()))


def encrypt(raw):
    return _fernet().encrypt((raw or "").encode()).decode() if raw else ""


def decrypt(token):
    if not token:
        return ""
    from cryptography.fernet import InvalidToken
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise SourceError("This data source's password can't be read: DATA_SOURCE_KEY changed. "
                          "Enter the password again in Admin > Data sources.")


# ---------------------------------------------------------------- lookups
def _clear(*args, **kwargs):
    with _lock:
        _memo.clear()


post_save.connect(_clear, sender=DataSource, dispatch_uid="ds-memo-save")
post_delete.connect(_clear, sender=DataSource, dispatch_uid="ds-memo-del")


def by_key(key):
    """"" -> the Default (.env) source; "s12" -> source #12. Only active sources."""
    key = key or ""
    now = time.monotonic()
    with _lock:
        hit = _memo.get(key)
        if hit and hit[0] > now:
            return hit[1]
    if key == "":
        src = DataSource.objects.filter(use_env=True).first()
        if src is None:                                   # first start before migrations seeded it
            src = DataSource(name="Default", use_env=True)
    elif key.startswith("s") and key[1:].isdigit():
        src = DataSource.objects.filter(pk=int(key[1:])).first()
    else:
        src = None
    if src is None or not src.active:
        raise SourceError("This data source doesn't exist or is switched off.")
    with _lock:
        _memo[key] = (now + MEMO_SECONDS, src)
    return src


def resolve(source):
    """None / "" / "s3" / 3 / DataSource -> an active DataSource."""
    if isinstance(source, DataSource):
        return source
    if source in (None, ""):
        return by_key("")
    if isinstance(source, int) or str(source).isdigit():
        src = DataSource.objects.filter(pk=int(source), active=True).first()
        if src is None:
            raise SourceError("This data source doesn't exist or is switched off.")
        return by_key(src.key)
    return by_key(str(source))


def config(src):
    """pymysql connection settings for a source (no database chosen)."""
    if src.use_env:
        cfg = dict(settings.TARGET_DB)
    else:
        cfg = {"host": src.host, "port": src.port, "user": src.user, "password": decrypt(src.password_encrypted),
               "database": src.default_database or None}
    return cfg


def allowed_databases(src):
    if src.use_env:
        return settings.ALLOWED_DATABASES
    return {d.strip() for d in src.allowed_databases.split(",") if d.strip()}


def default_database(src):
    return (settings.TARGET_DB.get("database") if src.use_env else src.default_database) or ""


def active_sources():
    sources = list(DataSource.objects.filter(active=True))
    return sources or [by_key("")]


def describe(src):
    if src.use_env:
        cfg = settings.TARGET_DB
        return f"{cfg['user']}@{cfg['host']}:{cfg['port']} (from .env)"
    return f"{src.user}@{src.host}:{src.port}"


def options():
    """For the editor's source picker."""
    return [{"key": s.key, "id": s.pk, "name": s.name, "default_db": default_database(s)} for s in active_sources()]


def location_for(source, database):
    return location(resolve(source).key, database)


def test_connection(source):
    """Connect, count databases, and warn when the login can do more than read."""
    from . import runner
    src = resolve(source)
    rows = runner._meta("SELECT VERSION()", source=src.key)
    dbs = runner.list_databases(refresh=True, source=src.key)
    warning = ""
    user = config(src)["user"]
    if user == "root":
        warning = "connects as root: use a SELECT-only user in production"
    else:
        grants = " ".join(r[0] for r in runner._meta("SHOW GRANTS", source=src.key)).upper()
        if any(w in grants for w in ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "DROP", "CREATE")):
            warning = "this login can change data: grant SELECT only"
        else:
            # Read-only, but still too strong: files on the server, other sessions' SQL, killing queries.
            extra = [w for w in ("FILE", "PROCESS", "SUPER", "CONNECTION_ADMIN", "LOCK TABLES", "GRANT OPTION")
                     if re.search(rf"\b{w}\b", grants)]
            if extra:
                warning = f"this login also has {', '.join(extra)}: grant only SELECT and SHOW VIEW"
    return {"version": f"MySQL {rows[0][0]}", "databases": len(dbs), "warning": warning}


__all__ = ["SourceError", "encrypt", "decrypt", "by_key", "resolve", "config", "allowed_databases",
           "default_database", "active_sources", "options", "location_for", "test_connection", "split_location"]
