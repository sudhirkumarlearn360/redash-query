"""Runs read-only SQL against the target MySQL."""
import datetime
import decimal
import re

import pymysql
import sqlparse
from django.conf import settings
from sqlparse import tokens as T
from django.core.cache import cache

ALLOWED = {"SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"}
# Already ends with LIMIT n / LIMIT n, m / LIMIT n OFFSET m?
ENDS_WITH_LIMIT = re.compile(r"\blimit\s+\d+(\s*(,|offset)\s*\d+)?\s*$", re.I)
# Things a SELECT can still do that are not "read a table": file access, locks,
# MySQL-only executable comments, and the server's own system schemas.
# Patterns are matched on the *token stream* (comments removed, string contents blanked),
# so "INTO/**/OUTFILE" or "INTO -- x\nOUTFILE" can't slip past them.
BLOCK_COMMENT = re.compile(r"/\*")  # includes /*! ... */ which MySQL runs as code
DASH_NO_SPACE = re.compile(r"--(?![ \t\r\n]|$)")  # MySQL only treats "-- " as a comment
FORBIDDEN = [
    (re.compile(r"\binto\s+(outfile|dumpfile)\b", re.I), "Writing to files is not allowed."),
    (re.compile(r"\bload_file\s*\(", re.I), "Reading server files is not allowed."),
    (re.compile(r"\bfor\s+(update|share)\b|\block\s+in\s+share\s+mode\b", re.I), "Locking reads are not allowed."),
    (re.compile(r"\b(get_lock|release_lock|sleep|benchmark)\s*\(", re.I), "That function is not allowed."),
    (re.compile(r"`?\b(mysql|performance_schema|sys)\b`?\s*\.", re.I), "System schemas (mysql, sys, performance_schema) are not allowed."),
]


class QueryError(Exception):
    pass


def check_sql(sql):
    statements = [s for s in sqlparse.parse(sql) if s.value.strip().strip(";").strip()]
    if len(statements) != 1:
        raise QueryError("Run exactly one statement.")
    first = statements[0].token_first(skip_cm=True)
    keyword = first.value.upper() if first else ""
    if keyword not in ALLOWED:
        raise QueryError(f"Only read-only statements are allowed ({', '.join(sorted(ALLOWED))}).")
    # Refuse the constructs where sqlparse and MySQL can disagree on string/comment
    # boundaries (block comments incl. /*! */ executable ones, backslash escapes).
    # Without them both read the text the same way, so the checks below are reliable.
    if BLOCK_COMMENT.search(sql):
        raise QueryError("Block comments (/* */) are not allowed. Use '-- ' or '#' comments.")
    if "\\" in sql:
        raise QueryError("Backslashes are not allowed. For quotes inside strings, double them: 'it''s'.")
    if DASH_NO_SPACE.search(sql):
        # sqlparse reads "--x" as a comment, MySQL reads it as code: refuse the ambiguity.
        raise QueryError("Write comments as '-- ' (two dashes and a space).")
    # Fail closed: block if EITHER the raw text or the comment-free token stream matches.
    normalized = _normalized(statements[0])
    for pattern, message in FORBIDDEN:
        if pattern.search(sql) or pattern.search(normalized):
            raise QueryError(message)
    return statements[0].value.strip().rstrip(";")


def _normalized(statement):
    """Tokens joined by single spaces, with comments dropped and quoted strings blanked."""
    parts = []
    for tok in statement.flatten():
        if tok.is_whitespace or tok.ttype in T.Comment:
            continue
        parts.append("''" if tok.ttype in T.String.Single else tok.value)
    return " ".join(parts)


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
        raise QueryError(str(e.args[-1]))
    finally:
        conn.close()


def list_databases(refresh=False):
    if not refresh and (dbs := cache.get("sd:dbs")) is not None:
        return dbs
    allowed = settings.ALLOWED_DATABASES
    dbs = [r[0] for r in _meta("SHOW DATABASES")
           if r[0] not in SYSTEM_DBS and (not allowed or r[0] in allowed)]
    cache.set("sd:dbs", dbs, settings.SCHEMA_CACHE_SECONDS)
    return dbs


def schema(database, refresh=False):
    """{table: [columns]} for one database, cached (one information_schema read per TTL)."""
    key = f"sd:schema:{database}"
    if not refresh and (out := cache.get(key)) is not None:
        return out
    out = {}
    rows = _meta(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = %s ORDER BY table_name, ordinal_position",
        (database,),
    )
    for table, column in rows:
        out.setdefault(table, []).append(column)
    cache.set(key, out, settings.SCHEMA_CACHE_SECONDS)
    return out


def with_row_limit(sql):
    """Add LIMIT to SELECT/WITH queries that don't end with one, so MySQL stops early
    instead of sending millions of rows that we would throw away."""
    first = sqlparse.parse(sql)[0].token_first(skip_cm=True)
    if first and first.value.upper() in ("SELECT", "WITH") and not ENDS_WITH_LIMIT.search(sql):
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
        raise QueryError(str(e.args[-1]))
    finally:
        conn.close()
    truncated = len(rows) > settings.MAX_ROWS
    rows = [[_clean(v) for v in r] for r in rows[: settings.MAX_ROWS]]
    return {"columns": columns, "rows": rows, "truncated": truncated}
