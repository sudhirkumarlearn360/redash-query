"""Runs read-only SQL against the target MySQL."""
import datetime
import decimal
import hashlib
import re
import time

import pymysql
from django.conf import settings
from django.core.cache import cache

ALLOWED = {"SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"}
# Already ends with LIMIT n / LIMIT n, m / LIMIT n OFFSET m?
ENDS_WITH_LIMIT = re.compile(r"\blimit\s+\d+(\s*(,|offset)\s*\d+)?\s*$", re.I)
# Constructs refused outright, so our MySQL-rules lexer (_mask) never has to guess:
BLOCK_COMMENT = re.compile(r"/\*")                       # incl. /*! */ which MySQL runs as code
DASH_NO_SPACE = re.compile(r"--(?![ \t\r\n]|$)")         # "--x" is code in MySQL, looks like a comment
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Things a SELECT can still do that are not "read a table": file access, locks,
# and the server's own system schemas. Checked on the raw text AND on the masked text.
FORBIDDEN = [
    (re.compile(r"\binto\s+(outfile|dumpfile)\b", re.I), "Writing to files is not allowed."),
    (re.compile(r"\bload_file\s*\(", re.I), "Reading server files is not allowed."),
    (re.compile(r"\bfor\s+(update|share)\b|\block\s+in\s+share\s+mode\b", re.I), "Locking reads are not allowed."),
    (re.compile(r"\b(get_lock|release_lock|sleep|benchmark)\s*\(", re.I), "That function is not allowed."),
    (re.compile(r"[`\"]?\b(mysql|performance_schema|sys)\b[`\"]?\s*\.", re.I), "System schemas (mysql, sys, performance_schema) are not allowed."),
]


class QueryError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code            # MySQL error number when there is one (e.g. 3024 = time limit)


ER_QUERY_TIMEOUT = 3024


def _mask(sql):
    """Same-length copy of sql, lexed with MySQL's own rules: '#' and '-- ' comments
    become spaces and single-quoted string contents become spaces. Double-quoted and
    backtick text stays visible (under ANSI_QUOTES they are identifiers, so fail closed).
    No dollar quoting, no backslash escapes (backslashes are refused before this runs)."""
    out, i, n = list(sql), 0, len(sql)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = sql[i]
        if c in "'\"`":
            start, i = i, i + 1
            while i < n:
                if sql[i] == c:
                    if i + 1 < n and sql[i + 1] == c:   # doubled quote inside the string
                        i += 2
                        continue
                    break
                i += 1
            if c == "'":
                blank(start + 1, i)
            i += 1
        elif c == "#" or (sql.startswith("--", i) and (i + 2 >= n or sql[i + 2].isspace())):
            start = i
            while i < n and sql[i] != "\n":
                i += 1
            blank(start, i)
        else:
            i += 1
    return "".join(out)


def _split(sql, masked):
    """(start, end) of each ';'-separated part that contains code."""
    parts, start = [], 0
    for i, ch in enumerate(masked + ";"):
        if ch == ";":
            if masked[start:i].strip():
                parts.append((start, i))
            start = i + 1
    return parts


def check_sql(sql):
    if len(sql) > settings.MAX_SQL_CHARS:      # before any lexing/regex work
        raise QueryError(f"Query is too long (over {settings.MAX_SQL_CHARS:,} characters).")
    # Refuse anything our lexer would have to guess about, before lexing.
    if CONTROL_CHARS.search(sql):
        raise QueryError("The query contains invisible control characters.")
    if BLOCK_COMMENT.search(sql):
        raise QueryError("Block comments (/* */) are not allowed. Use '-- ' or '#' comments.")
    if "\\" in sql:
        raise QueryError("Backslashes are not allowed. For quotes inside strings, double them: 'it''s'.")
    if DASH_NO_SPACE.search(sql):
        raise QueryError("Write comments as '-- ' (two dashes and a space).")

    masked = _mask(sql)
    parts = _split(sql, masked)
    if len(parts) != 1:
        raise QueryError("Run exactly one statement." if parts else "Nothing to run.")
    a, b = parts[0]
    first = re.match(r"\s*([A-Za-z]+)", masked[a:b])
    if not first or first.group(1).upper() not in ALLOWED:
        raise QueryError(f"Only read-only statements are allowed ({', '.join(sorted(ALLOWED))}).")
    # Fail closed: block if EITHER the raw text or the comment-free masked text matches.
    for pattern, message in FORBIDDEN:
        if pattern.search(sql) or pattern.search(masked):
            raise QueryError(message)
    return sql[a:b].strip()


def _clean(v):
    if isinstance(v, (datetime.date, datetime.datetime, datetime.time, datetime.timedelta)):
        return str(v)
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return v


SYSTEM_DBS = {"information_schema", "mysql", "performance_schema", "sys"}


def _connect(database=None):
    cfg = dict(settings.TARGET_DB)
    if not settings.DEBUG and cfg["user"] == "root":
        # Fail closed: the SQL checks are a safety net, MySQL grants are the real guard.
        raise QueryError("Refusing to run as MySQL root with DEBUG off. Set MYSQL_USER to a read-only user.")
    if database:
        cfg["database"] = database
    try:
        return pymysql.connect(**cfg, connect_timeout=5, charset="utf8mb4")
    except pymysql.MySQLError as e:
        raise QueryError(f"Connection failed: {e.args[-1]}")


def _meta(sql, params=()):
    """Internal metadata lookups (fixed SQL, bound params)."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    except pymysql.MySQLError as e:
        raise QueryError(str(e.args[-1]), e.args[0] if len(e.args) > 1 else None)
    finally:
        conn.close()


def list_databases(refresh=False):
    if not refresh and (dbs := cache.get("sd:dbs")) is not None:
        return dbs
    allowed = settings.ALLOWED_DATABASES
    dbs = [r[0] for r in _meta("SHOW DATABASES")
           if r[0] not in SYSTEM_DBS and (not allowed or r[0] in allowed)]
    cache.set("sd:dbs", dbs, settings.SCHEMA_CHECK_SECONDS)  # SHOW DATABASES is cheap: new ones appear fast
    return dbs


def schema_version(database, refresh=False):
    """Short fingerprint of a database's tables, columns and indexes. It changes when one is
    created, dropped or renamed, and on every manual refresh (↻). Every per-database cache
    (schema, table facts, column types, health checks) has it in its key, so they all renew
    together. Checked against MySQL at most every SCHEMA_CHECK_SECONDS."""
    key, nonce_key = f"sd:schema-ver:{database}", f"sd:schema-nonce:{database}"
    if refresh:
        cache.set(nonce_key, time.time_ns(), None)
    elif (ver := cache.get(key)) is not None:
        return ver
    row = _meta(
        "SELECT (SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = %s),"
        " (SELECT SUM(CRC32(table_name)) FROM information_schema.tables WHERE table_schema = %s),"
        " (SELECT MAX(create_time) FROM information_schema.tables WHERE table_schema = %s),"
        " (SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = %s),"
        " (SELECT SUM(CRC32(CONCAT(table_name, '.', column_name))) FROM information_schema.columns"
        "  WHERE table_schema = %s),"
        " (SELECT SUM(CRC32(CONCAT(table_name, '.', index_name, '.', column_name, '.', seq_in_index)))"
        "  FROM information_schema.statistics WHERE table_schema = %s)",
        (database,) * 6,
    )[0]
    raw = "|".join(str(v) for v in row) + f"|{cache.get(nonce_key, 0)}"
    ver = hashlib.sha1(raw.encode()).hexdigest()[:12]
    cache.set(key, ver, settings.SCHEMA_CHECK_SECONDS)
    return ver


def schema(database, refresh=False):
    """{table: [columns]} for one database. The full read is cached and reused until
    schema_version() changes (new/dropped/renamed table or column) or the TTL ends."""
    key = f"sd:schema:{database}"
    ver = schema_version(database, refresh)
    if not refresh and isinstance(hit := cache.get(key), dict) and hit.get("ver") == ver:
        return hit["tables"]
    out = {}
    rows = _meta(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = %s ORDER BY table_name, ordinal_position",
        (database,),
    )
    for table, column in rows:
        out.setdefault(table, []).append(column)
    cache.set(key, {"ver": ver, "tables": out}, settings.SCHEMA_CACHE_SECONDS)
    return out


def with_row_limit(sql):
    """Add LIMIT to SELECT/WITH queries that don't end with one, so MySQL stops early
    instead of sending millions of rows that we would throw away."""
    masked = _mask(sql)  # comments blanked: "... LIMIT 5 -- note" still counts as having a LIMIT
    first = re.match(r"\s*([A-Za-z]+)", masked)
    if first and first.group(1).upper() in ("SELECT", "WITH") and not ENDS_WITH_LIMIT.search(masked.rstrip()):
        return f"{sql}\nLIMIT {settings.MAX_ROWS + 1}"  # newline: safe after a trailing -- comment
    return sql


def run(sql, database=None):
    sql = with_row_limit(check_sql(sql))
    if database and database not in list_databases():
        raise QueryError(f"Unknown database: {database}")
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            # Defence in depth: read-only transaction + server-side timeout.
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute(f"SET SESSION MAX_EXECUTION_TIME = {int(settings.QUERY_TIMEOUT_MS)}")
            cur.execute("START TRANSACTION READ ONLY")
            cur.execute(sql)
            columns = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(settings.MAX_ROWS + 1)
            conn.rollback()
    except pymysql.MySQLError as e:
        raise QueryError(str(e.args[-1]), e.args[0] if len(e.args) > 1 else None)
    finally:
        conn.close()
    truncated = len(rows) > settings.MAX_ROWS
    rows = [[_clean(v) for v in r] for r in rows[: settings.MAX_ROWS]]
    return {"columns": columns, "rows": rows, "truncated": truncated}


def explain(sql, database=None, timeout_ms=5000):
    """EXPLAIN FORMAT=JSON for a SELECT/WITH (planned, not executed). Returns (plan, sql_checked)
    or (None, sql_checked) for statements that can't be explained."""
    import json

    checked = with_row_limit(check_sql(sql))
    first = re.match(r"\s*([A-Za-z]+)", _mask(checked))
    if not first or first.group(1).upper() not in ("SELECT", "WITH"):
        return None, checked
    if database and database not in list_databases():
        raise QueryError(f"Unknown database: {database}")
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute(f"SET SESSION MAX_EXECUTION_TIME = {int(timeout_ms)}")
            cur.execute("START TRANSACTION READ ONLY")
            cur.execute("EXPLAIN FORMAT=JSON " + checked)
            row = cur.fetchone()
            cur.execute("SELECT VERSION()")
            version = cur.fetchone()[0]
            conn.rollback()
    except pymysql.MySQLError as e:
        raise QueryError(str(e.args[-1]), e.args[0] if len(e.args) > 1 else None)
    finally:
        conn.close()
    plan = json.loads(row[0])
    plan["_mysql_version"] = version
    return plan, checked


def table_facts(database, table):
    """Row estimate, size and indexes for one table (cached until the schema version changes)."""
    key = f"sd:facts:{database}:{schema_version(database)}:{table}"
    if (facts := cache.get(key)) is not None:
        return facts
    info = _meta("SELECT table_rows, data_length + index_length FROM information_schema.tables "
                 "WHERE table_schema = %s AND table_name = %s", (database, table))
    if not info:
        return None
    idx = {}
    for name, col, non_unique in _meta(
            "SELECT index_name, column_name, non_unique FROM information_schema.statistics "
            "WHERE table_schema = %s AND table_name = %s ORDER BY index_name, seq_in_index", (database, table)):
        idx.setdefault(name, {"name": name, "columns": [], "unique": not non_unique})["columns"].append(col)
    facts = {"table": table, "rows": int(info[0][0] or 0), "size_mb": round((info[0][1] or 0) / 1048576, 1),
             "indexes": list(idx.values())}
    cache.set(key, facts, settings.SCHEMA_CACHE_SECONDS)
    return facts
