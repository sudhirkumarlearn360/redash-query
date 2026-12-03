"""Runs read-only SQL against the target MySQL."""
import datetime
import decimal
import hashlib
import json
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
    # EXPLAIN ANALYZE really executes the query, which would sidestep the heavy-query approval.
    (re.compile(r"^\s*(explain|describe|desc)\b[\s\S]*?\banalyze\b", re.I),
     "EXPLAIN ANALYZE runs the whole query. Use 🩺 Check health for an estimate instead."),
]


class QueryError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code            # MySQL error number when there is one (e.g. 3024 = time limit)


ER_QUERY_TIMEOUT = 3024
ER_CONNECTION_LOST = (2006, 2013)
# The database is busy or unreachable right now (not a problem with the SQL itself).
TRANSIENT_ERRORS = {"connect", 1040, 1053, 1203, 1205, 1213, 1317, 1927, 2002, 2003, 2006, 2013, 2055}


class ResultTooLarge(QueryError):
    """More rows/bytes than the browser safety cap. Nothing is cut silently: the caller shows a hint."""

    def __init__(self, message, reason):
        super().__init__(message, "too_large")
        self.reason = reason       # "rows" or "size"


def _friendly(e):
    """MySQL error -> QueryError with a plain message (and the MySQL error number)."""
    code = e.args[0] if len(e.args) > 1 else None
    msg = str(e.args[-1])
    if code == ER_QUERY_TIMEOUT:
        msg = (f"Stopped after {settings.QUERY_TIMEOUT_MS // 1000} s (QUERY_TIMEOUT_MS): the query took too long. "
               "Add a WHERE filter, aggregate with GROUP BY, or add a LIMIT.")
    elif code in ER_CONNECTION_LOST:
        msg = "Lost the connection to the database while running. Try again."
    return QueryError(msg, code)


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
    # Fail closed: block if the raw text, the comment-free masked text, OR the extracted statement
    # matches. The statement on its own matters for anchored rules: "; EXPLAIN ANALYZE ..." starts
    # with an empty statement, but what runs is the EXPLAIN ANALYZE.
    for pattern, message in FORBIDDEN:
        if any(pattern.search(text) for text in (sql, masked, sql[a:b], masked[a:b])):
            raise QueryError(message)
    return sql[a:b].strip()


JS_SAFE_INT = 2 ** 53


def _clean(v):
    """Make a MySQL value JSON-safe without losing anything:
    big integers / long decimals become strings (JavaScript would round them), binary that
    isn't text becomes 0x-hex, dates become ISO-like strings."""
    if isinstance(v, (datetime.date, datetime.datetime, datetime.time, datetime.timedelta)):
        return str(v)
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if -JS_SAFE_INT < v < JS_SAFE_INT else str(v)
    if isinstance(v, decimal.Decimal):
        if not v.is_finite():
            return str(v)
        digits = len(v.as_tuple().digits)
        if digits > 15:
            return str(v)
        return int(v) if v == v.to_integral_value() and v.as_tuple().exponent >= 0 else float(v)
    if isinstance(v, (bytes, bytearray)):
        try:
            return bytes(v).decode("utf-8")
        except UnicodeDecodeError:
            return "0x" + bytes(v).hex()
    return v


def _encoded_size(row):
    """Bytes this row takes in the JSON response. Counts the escaped form, not characters:
    'नमस्ते' is 6 characters but 36 bytes as \\uXXXX escapes."""
    return sum(len(json.dumps(v)) if isinstance(v, str) else 24 for v in row) + 2 * len(row)


def unique_columns(names):
    """SELECT a.id, b.id -> ['id', 'id_2'] so charts, X/Y pickers and JSON keys stay unambiguous."""
    seen, out = {}, []
    for name in names:
        base, n = name, seen.get(name, 0)
        seen[name] = n + 1
        if n:
            name = f"{base}_{n + 1}"
            while name in seen:
                n += 1
                name = f"{base}_{n + 1}"
            seen[name] = 1
        out.append(name)
    return out


SYSTEM_DBS = {"information_schema", "mysql", "performance_schema", "sys"}


META_READ_TIMEOUT = 30          # seconds: schema / metadata lookups never hang a worker


def _read_timeout():
    """Socket read limit for query connections: longer than any server-side time limit we set."""
    return max(settings.QUERY_TIMEOUT_MS, settings.DOWNLOAD_TIMEOUT_MS) // 1000 + 30


def _connect(database=None, read_timeout=None, init_command=None):
    cfg = dict(settings.TARGET_DB)
    if not settings.DEBUG and cfg["user"] == "root":
        # Fail closed: the SQL checks are a safety net, MySQL grants are the real guard.
        raise QueryError("Refusing to run as MySQL root with DEBUG off. Set MYSQL_USER to a read-only user.")
    if database:
        cfg["database"] = database
    try:
        return pymysql.connect(**cfg, connect_timeout=5, charset="utf8mb4", init_command=init_command,
                               read_timeout=read_timeout or META_READ_TIMEOUT, write_timeout=30)
    except pymysql.MySQLError as e:
        raise QueryError(f"Connection failed: {e.args[-1]}", "connect")


def _meta(sql, params=()):
    """Internal metadata lookups (fixed SQL, bound params)."""
    return _meta_many([(sql, params)])[0]


def _meta_many(statements):
    """Several metadata lookups over ONE connection -> list of row lists."""
    conn = _connect()
    try:
        out = []
        with conn.cursor() as cur:
            for sql, params in statements:
                cur.execute(sql, params)
                out.append(cur.fetchall())
        return out
    except pymysql.MySQLError as e:
        raise _friendly(e)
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
    stale_key = key + ":stale"
    if refresh:
        cache.set(nonce_key, time.time_ns(), None)
    elif (ver := cache.get(key)) is not None:
        return ver
    elif not cache.add(f"{key}:lock", 1, 10) and (ver := cache.get(stale_key)) is not None:
        return ver                     # another request is re-checking right now: use the last answer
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
    cache.set(stale_key, ver, settings.SCHEMA_CACHE_SECONDS)
    cache.delete(f"{key}:lock")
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


def with_row_limit(sql, n):
    """Add 'LIMIT n' to SELECT/WITH queries that don't end with a LIMIT already."""
    masked = _mask(sql)  # comments blanked: "... LIMIT 5 -- note" still counts as having a LIMIT
    first = re.match(r"\s*([A-Za-z]+)", masked)
    if first and first.group(1).upper() in ("SELECT", "WITH") and not ENDS_WITH_LIMIT.search(masked.rstrip()):
        return f"{sql}\nLIMIT {int(n)}"  # newline: safe after a trailing -- comment
    return sql


def has_own_limit(sql):
    return with_row_limit(sql, 1) == sql


def guarded_sql(sql, limit=False, guard=True):
    """The SQL actually sent to MySQL. limit=True: the user's 'Limit N' tick box. Otherwise a
    guard 'LIMIT cap+1' so MySQL stops right after the browser cap (we then report 'too large',
    never a silently cut table)."""
    sql = check_sql(sql)
    if limit:
        return with_row_limit(sql, settings.LIMIT_ROWS)
    # guard=False: downloads run WITHOUT the browser cap, so they must be planned without it too.
    return with_row_limit(sql, settings.MAX_RESULT_ROWS + 1) if guard else sql


def _open(database, timeout_ms):
    """Read-only connection + unbuffered cursor (rows stream instead of all landing in memory)."""
    if database and database not in list_databases():
        raise QueryError(f"Unknown database: {database}")
    # Defence in depth: read-only session + server-side time limit, set as the connection opens.
    conn = _connect(database, read_timeout=_read_timeout(),
                    init_command=f"SET SESSION transaction_read_only = 1, SESSION max_execution_time = {int(timeout_ms)}")
    cur = conn.cursor(pymysql.cursors.SSCursor)
    try:
        cur.execute("START TRANSACTION READ ONLY")
    except pymysql.MySQLError as e:
        conn.close()
        raise _friendly(e)
    return conn, cur


def _abort(conn, cur=None):
    """Stop a query whose rows we no longer want. Closing an unbuffered cursor normally would
    read ALL remaining rows first, so: KILL QUERY from a second connection, then drop the socket."""
    try:
        killer = _connect()
        try:
            with killer.cursor() as k:
                k.execute("KILL QUERY %s", (conn.thread_id(),))
        finally:
            killer.close()
    except (QueryError, pymysql.MySQLError):
        pass                                  # the socket close below still ends it
    conn._force_close()
    # Tell PyMySQL the result is finished, so garbage collection doesn't try to drain the
    # (now closed) socket and print "Exception ignored" warnings.
    if cur is not None:
        result = getattr(cur, "_result", None)
        if result is not None:
            result.unbuffered_active = False
        cur.connection = None
    conn._result = None


def run(sql, database=None, limit=False):
    """Run one read-only statement and return every row, up to the browser safety cap.
    -> {columns, rows, row_count, limited, bytes} or raises ResultTooLarge / QueryError."""
    own_limit = has_own_limit(check_sql(sql))
    sql = guarded_sql(sql, limit)
    cap, max_bytes = settings.MAX_RESULT_ROWS, settings.MAX_RESULT_MB * 1024 * 1024
    conn, cur = _open(database, settings.QUERY_TIMEOUT_MS)
    rows, size, over = [], 0, None
    try:
        cur.execute(sql)
        columns = unique_columns([d[0] for d in cur.description or []])
        while cur.description and not over:
            batch = cur.fetchmany(2000)
            if not batch:
                break
            for raw in batch:
                row = [_clean(v) for v in raw]
                size += _encoded_size(row)
                rows.append(row)
                if len(rows) > cap:
                    over = "rows"
                    break
                if size > max_bytes:
                    over = "size"
                    break
        if not over:
            conn.rollback()
    except pymysql.MySQLError as e:
        over = over or "error"
        raise _friendly(e)
    finally:
        if over:
            _abort(conn, cur)
        else:
            conn.close()
    if over == "rows":
        raise ResultTooLarge(f"This query returns more than {cap:,} rows — too many to show in the browser.", "rows")
    if over == "size":
        raise ResultTooLarge(f"This result is larger than {settings.MAX_RESULT_MB} MB — too big to show in the "
                             "browser.", "size")
    return {"columns": columns, "rows": rows, "row_count": len(rows), "bytes": size,
            "has_result": bool(columns),
            "limited": bool(limit and not own_limit and len(rows) >= settings.LIMIT_ROWS)}


def stream(sql, database=None, limit=False, timeout_ms=None, batch=2000, clean=True):
    """Generator for downloads: yields the column list, then lists of rows (JSON-safe when
    clean=True, raw MySQL values otherwise). No row cap.
    The connection is closed (or the query killed) whenever the consumer stops early."""
    sql = check_sql(sql)
    if limit:
        sql = with_row_limit(sql, settings.LIMIT_ROWS)
    conn, cur = _open(database, timeout_ms or settings.DOWNLOAD_TIMEOUT_MS)
    finished = False
    try:
        try:
            cur.execute(sql)
            yield unique_columns([d[0] for d in cur.description or []])
            while cur.description:
                rows = cur.fetchmany(batch)
                if not rows:
                    break
                yield [[_clean(v) for v in r] for r in rows] if clean else [list(r) for r in rows]
            conn.rollback()
            finished = True
        except pymysql.MySQLError as e:
            raise _friendly(e)
    finally:
        if finished:
            conn.close()
        else:
            _abort(conn, cur)     # error, timeout or the client went away: stop MySQL too


def explain(sql, database=None, timeout_ms=5000, limit=False, guard=True):
    """EXPLAIN FORMAT=JSON for a SELECT/WITH (planned, not executed). Returns (plan, sql_checked)
    or (None, sql_checked) for statements that can't be explained."""
    import json

    checked = guarded_sql(sql, limit, guard)   # plan exactly what will be sent (run or download)
    first = re.match(r"\s*([A-Za-z]+)", _mask(checked))
    if not first or first.group(1).upper() not in ("SELECT", "WITH"):
        return None, checked
    if database and database not in list_databases():
        raise QueryError(f"Unknown database: {database}")
    conn = _connect(database, init_command="SET SESSION transaction_read_only = 1, "
                                           f"SESSION max_execution_time = {int(timeout_ms)}")
    try:
        with conn.cursor() as cur:
            cur.execute("START TRANSACTION READ ONLY")
            cur.execute("EXPLAIN FORMAT=JSON " + checked)
            row = cur.fetchone()
            cur.execute("SELECT VERSION()")
            version = cur.fetchone()[0]
            conn.rollback()
    except pymysql.MySQLError as e:
        raise _friendly(e)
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
    info, index_rows = _meta_many([
        ("SELECT table_rows, data_length + index_length FROM information_schema.tables "
         "WHERE table_schema = %s AND table_name = %s", (database, table)),
        ("SELECT index_name, column_name, non_unique FROM information_schema.statistics "
         "WHERE table_schema = %s AND table_name = %s ORDER BY index_name, seq_in_index", (database, table)),
    ])
    if not info:
        return None
    idx = {}
    for name, col, non_unique in index_rows:
        idx.setdefault(name, {"name": name, "columns": [], "unique": not non_unique})["columns"].append(col)
    facts = {"table": table, "rows": int(info[0][0] or 0), "size_mb": round((info[0][1] or 0) / 1048576, 1),
             "indexes": list(idx.values())}
    cache.set(key, facts, settings.SCHEMA_CACHE_SECONDS)
    return facts
