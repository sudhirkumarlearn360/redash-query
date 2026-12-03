"""Built-in query health check: EXPLAIN the query (without running it), estimate how much
work MySQL will do, and turn known anti-patterns into plain-language findings with fixes.

Supports MySQL EXPLAIN JSON format v2 (MySQL 8.3+/9: iterator tree) and v1 (MySQL 5.7/8.0).
All numbers are MySQL's own estimates, so the result is labelled as an estimate.
"""
import hashlib
import re

from django.conf import settings
from django.core.cache import cache

from . import runner
from .models import LEVELS, UNESTIMATED, QueryRun, fingerprint, is_heavy, location, split_location  # noqa: F401

LABELS = {
    "fast": ("Fast", "should finish in under a second"),
    "moderate": ("Moderate", "may take a few seconds"),
    "slow": ("Slow", "may take tens of seconds or more"),
    "choke": ("Will choke", "likely to hit the time limit and put heavy load on the database"),
    UNESTIMATED: ("Can't estimate", "MySQL took too long just to plan it, so it is treated as heavy"),
}
BLOCKING = {"sort", "aggregate", "temp_table_aggregate", "window", "materialize", "group"}
SMALL_TABLE = 10_000
ANALYZER_VERSION = 9   # bump when the rules change, so cached results are recomputed
BIG_SORT = 100_000


# ---------------------------------------------------------------- plan parsing
def _v2_access(node):
    a = node.get("access_type")
    if a == "table":
        return "full_scan"
    if a == "index":
        kind = node.get("index_access_type", "")
        return {"index_scan": "index_scan", "index_range_scan": "range",
                "dynamic_index_range_scan": "range"}.get(kind, "lookup")
    return a or ""


def _walk_v2(node, nodes, parent=None):
    """Returns (rows_examined, rows_produced) for the subtree and fills `nodes`."""
    children = node.get("inputs", [])
    access = _v2_access(node)
    rows = float(node.get("estimated_rows") or 0)
    entry = {"op": node.get("operation", ""), "access": access, "rows": rows,
             "table": node.get("table_name"), "schema": node.get("schema_name"),
             "alias": node.get("alias"), "index": node.get("index_name"),
             "filter_cols": [], "inner_of_loop": False, "blocking": access in BLOCKING,
             "no_condition": False}
    if parent is not None and parent.get("access_type") == "filter":
        entry["filter_cols"] = parent.get("filter_columns", [])
    nodes.append(entry)
    # Subqueries are walked separately: a DEPENDENT one runs once per row it is checked against.
    subs = [c for c in children if c.get("subquery")]
    children = [c for c in children if not c.get("subquery")]
    results = []
    for i, child in enumerate(children):
        before = len(nodes)
        results.append(_walk_v2(child, nodes, node))
        if node.get("join_algorithm") == "nested_loop" and i == 1:
            for n in nodes[before:]:
                n["inner_of_loop"] = True
    if node.get("join_algorithm") == "nested_loop" and len(results) == 2:
        (e_o, p_o), (e_i, _) = results
        examined = e_o + max(p_o, 1) * e_i            # inner side runs once per outer row
    elif node.get("join_algorithm") == "hash":
        examined = sum(e for e, _ in results) + rows  # build + probe + every combination it emits
        # no equality between two many-row sides = every row paired with every row
        entry["no_condition"] = (len(results) == 2 and not node.get("hash_condition")
                                 and min(p for _, p in results) >= 100)
    else:
        examined = sum(e for e, _ in results)
    if not children:
        return _add_subqueries(node, subs, rows, rows, rows, nodes)
    produced = rows or results[-1][1]
    if access == "limit" and _simple_read(node):
        # Only a plain single-table read really stops after N rows. With a filter or a join,
        # MySQL's row estimates can be far off (a rare WHERE match still scans everything),
        # so no credit is given there: better to ask for approval than to under-estimate.
        e, p = results[0]
        stopped = float(node.get("limit", 0)) * e / max(p, 1)                    # stops early
        if stopped < examined:
            examined, entry["early_stop"] = stopped, True
    return _add_subqueries(node, subs, examined, produced, results[0][1], nodes)


def _add_subqueries(node, subs, examined, produced, fed, nodes):
    """Condition subqueries run per row fed into this node, select-list ones per row it produces."""
    for sub, per in [(s, fed) for s in subs] + [(s, produced) for s in node.get("inputs_from_select_list", [])]:
        e, _ = _walk_v2(sub, nodes)
        examined += e * max(per, 1) if sub.get("dependent") else e
    return examined, produced


def _result_rows(root):
    """Rows the query returns (MySQL estimate). Our own guard 'LIMIT cap+1' is looked through,
    so a 10M-row SELECT * is reported as 10M (too many to show), not 100,001."""
    rows = float(root.get("estimated_rows") or 0)
    if _v2_access(root) == "limit" and root.get("inputs"):
        before = float(root["inputs"][0].get("estimated_rows") or 0)
        limit = float(root.get("limit") or 0)
        rows = before if limit == settings.MAX_RESULT_ROWS + 1 else min(before, limit or before)
    return rows


def _simple_read(node):
    """True when everything under this node is one table being read: no filter, join, sort,
    grouping or temporary table."""
    for child in node.get("inputs", []):
        if (child.get("join_algorithm") or child.get("access_type") in ("filter", "join")
                or _v2_access(child) in BLOCKING or not _simple_read(child)):
            return False
    return True


def _has_blocking(node):
    return any(_v2_access(c) in BLOCKING or _has_blocking(c) for c in node.get("inputs", []))


V1_ACCESS = {"ALL": "full_scan", "index": "index_scan", "range": "range", "index_merge": "range"}


def _walk_v1(obj, nodes, flags, rows_in=1.0):
    """Collect tables from a v1 plan. Returns rows examined. rows_in = how many times this part runs
    per outer row; DEPENDENT subqueries are counted once per row they are checked against."""
    examined = 0.0
    if not isinstance(obj, (dict, list)):
        return 0.0
    if isinstance(obj, list):
        return sum(_walk_v1(v, nodes, flags, rows_in) for v in obj)
    if obj.get("using_filesort"):
        flags["sort"] = True
    if obj.get("using_temporary_table"):
        flags["temp"] = True
    rows_out = None
    if "nested_loop" in obj:
        produced = 1.0
        for i, item in enumerate(obj["nested_loop"]):
            t = item.get("table", {})
            per_scan = float(t.get("rows_examined_per_scan") or 0)
            examined += per_scan * max(produced, 1)
            _add_v1_table(t, nodes, inner=i > 0 and "using_join_buffer" not in t)
            examined += _walk_v1({k: v for k, v in t.items() if k != "table_name"}, nodes, flags,
                                 per_scan * max(produced, 1))
            produced = float(t.get("rows_produced_per_join") or produced)
        rows_out = produced
    if "table" in obj and isinstance(obj["table"], dict):
        t = obj["table"]
        per_scan = float(t.get("rows_examined_per_scan") or 0)
        examined += per_scan
        _add_v1_table(t, nodes, inner=False)
        # attached / derived subqueries live INSIDE the table entry
        examined += _walk_v1({k: v for k, v in t.items() if k != "table_name"}, nodes, flags, per_scan)
        rows_out = float(t.get("rows_produced_per_join") or per_scan)
    per_row = rows_out if rows_out is not None else rows_in
    for k, v in obj.items():
        if k in ("table", "nested_loop"):
            continue
        if k.endswith("subqueries") and isinstance(v, list):
            for sub in v:
                e = _walk_v1(sub, nodes, flags)
                examined += e * max(per_row, 1) if isinstance(sub, dict) and sub.get("dependent") else e
        else:
            examined += _walk_v1(v, nodes, flags, per_row)
    return examined


def _add_v1_table(t, nodes, inner):
    cond = t.get("attached_condition", "")
    alias = t.get("table_name")
    cols = re.findall(r"`[^`]+`\.`" + re.escape(alias or "") + r"`\.`([^`]+)`", cond) if alias else []
    nodes.append({"op": f"{t.get('access_type')} on {alias}", "access": V1_ACCESS.get(t.get("access_type"), "lookup"),
                  "rows": float(t.get("rows_examined_per_scan") or 0), "table": None, "schema": None,
                  "alias": alias, "index": t.get("key"), "filter_cols": cols, "inner_of_loop": inner,
                  "blocking": False})


def parse_plan(plan, masked_sql=""):
    """-> {'format', 'examined', 'nodes', 'sort', 'temp'}"""
    nodes = []
    if "query_plan" in plan:                                 # v2
        root = plan["query_plan"]
        examined, _ = _walk_v2(root, nodes)
        return {"format": "v2", "examined": examined, "nodes": nodes, "result_rows": _result_rows(root),
                "early_stop": any(n.get("early_stop") for n in nodes),
                "sort": any(n["access"] == "sort" for n in nodes),
                "temp": any("temporary" in n["op"].lower() for n in nodes)}
    flags = {"sort": False, "temp": False, "early_stop": False}   # v1
    examined = _walk_v1(plan.get("query_block", plan), nodes, flags)
    m = re.search(r"\blimit\s+(\d+)\s*$", masked_sql.strip(), re.I)
    # Credit only for "SELECT cols FROM one_table [LIMIT n]": no filter, subquery, join, sort or grouping
    # anywhere (checked on the whole statement, case-insensitively).
    after_from = re.split(r"\bfrom\b", masked_sql, maxsplit=1, flags=re.I)[-1]
    simple = (len(nodes) == 1 and "(" not in after_from and len(re.findall(r"\bselect\b", masked_sql, re.I)) == 1
              and not re.search(r"\b(where|having|join|order\s+by|group\s+by|distinct|union)\b|,",
                                re.sub(r"\blimit\s+\d+\s*$", "", after_from, flags=re.I), re.I))
    if m and simple and not flags["sort"] and not flags["temp"]:
        stopped = float(m.group(1)) * 10                     # no sort: MySQL stops near the LIMIT
        if stopped < examined:
            examined, flags["early_stop"] = stopped, True
    return {"format": "v1", "examined": examined, "nodes": nodes, "result_rows": None, **flags}


# ---------------------------------------------------------------- SQL text rules
def _aliases(masked):
    """alias -> table from FROM/JOIN clauses (needed for v1, which only reports aliases)."""
    out = {}
    for m in re.finditer(r"\b(?:from|join)\s+`?([\w$]+)`?(?:\s*\.\s*`?([\w$]+)`?)?(?:\s+(?:as\s+)?`?([\w$]+)`?)?",
                         masked, re.I):
        table = m.group(2) or m.group(1)
        out[table] = table
        alias = m.group(3)
        if alias and alias.upper() not in {"WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "ON", "GROUP", "ORDER",
                                           "LIMIT", "CROSS", "STRAIGHT_JOIN", "NATURAL", "USING", "HAVING", "UNION"}:
            out[alias] = table
    return out


def _text_findings(sql, masked):
    found = []
    where = re.split(r"\bwhere\b", masked, maxsplit=1, flags=re.I)
    where = where[1] if len(where) > 1 else ""
    for m in re.finditer(r"\blike\s+'", masked, re.I):
        if sql[m.end():m.end() + 1] == "%":
            found.append(("warn", "LIKE starts with %",
                          "A pattern like LIKE '%text' can't use an index, so MySQL reads every row.",
                          "Use a prefix match (LIKE 'text%'), or a FULLTEXT index with MATCH … AGAINST."))
            break
    # Bounded, non-overlapping pieces: no catastrophic backtracking on long input.
    if re.search(r"\b(date|year|month|day|lower|upper|trim|substr|substring|left|right|date_format|ifnull|coalesce|cast)"
                 r"\s{0,5}\(\s{0,5}[`\w.]{1,128}\s{0,5}(?:,[^()]{0,200})?\)\s{0,5}(=|<|>|!=|<>|\bin\b|\bbetween\b|\blike\b)",
                 where, re.I):
        found.append(("warn", "Function applied to a column in WHERE",
                      "Wrapping a column in a function (e.g. DATE(created_at) = …) stops MySQL using its index.",
                      "Compare the bare column with a range: created_at >= '2026-01-01' AND created_at < '2026-01-02'."))
    if re.search(r"\bor\b", where, re.I):
        found.append(("info", "OR in the WHERE clause",
                      "OR across different columns often prevents index use.",
                      "If it's slow, try IN (…) for one column, or split into two queries joined with UNION."))
    if re.search(r"\bselect\s+(distinct\s+)?\*", masked, re.I):
        found.append(("info", "SELECT *",
                      "Reading every column moves more data than needed.",
                      "List only the columns you use."))
    return found


# ---------------------------------------------------------------- main entry
def analyze(sql, database=None, limit=False, guard=True, bound=None):
    """Health check for one statement (limit=True: with the 'Limit N' tick box on).
    database is a location (data source + database). bound = params.bind() result when the SQL has
    {{ parameters }}: the plan uses those values. Cached per SQL fingerprint, values, schema version
    and limit flag."""
    fp = fingerprint(database, sql)
    try:
        ver = runner.schema_version(database) if database else "-"   # new index / manual refresh -> fresh check
    except runner.QueryError:
        ver = "-"                       # MySQL unreachable: _analyze() reports it as "Can't check"
    # The verdict depends on the .env thresholds too: changing them must not reuse old verdicts.
    limits = (f"{settings.HEALTH_WARN_ROWS}-{settings.HEALTH_DANGER_ROWS}-{settings.MAX_RESULT_ROWS}-"
              f"{settings.RESULT_HINT_ROWS}-{settings.LIMIT_ROWS}")
    run_sql, args = (bound[0], bound[1]) if bound and bound[1] is not None else (sql, None)
    values = hashlib.sha1(repr(args).encode()).hexdigest()[:10] if args is not None else "-"
    key = f"sd:analysis:v{ANALYZER_VERSION}:{ver}:{limits}:{int(bool(limit))}{int(bool(guard))}:{values}:{fp}"
    result = cache.get(key)
    if result is None:
        result = _analyze(run_sql, database, bool(limit), bool(guard), args)
        if not result.get("transient"):          # a database hiccup must not be remembered
            cache.set(key, result, settings.SCHEMA_CACHE_SECONDS)
    result = dict(result)
    result["history"] = _history(fp)
    return result


# EXPLAIN errors that mean the SQL can't run either (syntax, unknown table/column/database/function, ...).
BROKEN_SQL_ERRORS = {1052, 1054, 1055, 1060, 1064, 1049, 1109, 1111, 1146, 1222, 1241, 1242, 1248, 1305, 1582, 1583,
                     1630}


def _analyze(sql, database, limit=False, guard=True, args=None):
    src_key, _ = split_location(database)
    try:
        plan, checked = runner.explain(sql, database, limit=limit, guard=guard, args=args)
    except runner.QueryError as e:
        if e.code == runner.ER_QUERY_TIMEOUT:      # even planning is too slow: don't guess "fast"
            label, estimate = LABELS[UNESTIMATED]
            return {"level": UNESTIMATED, "label": label, "estimate": estimate, "findings": [], "tables": []}
        if e.code in runner.TRANSIENT_ERRORS:      # busy / unreachable: fail closed, check again next time
            return {"level": UNESTIMATED, "label": "Can't check now", "transient": True, "findings": [],
                    "tables": [], "estimate": "Couldn't reach the database to estimate this query, so it is "
                                              "treated as heavy for now. Try again in a moment."}
        if e.code is None or e.code == "config" or e.code in BROKEN_SQL_ERRORS:
            # The SQL itself is wrong (or refused): running it fails the same way, with MySQL's real message.
            return {"level": "unknown", "label": "Can't check", "estimate": str(e), "findings": [], "tables": []}
        # Anything else (e.g. no SHOW VIEW right on a view) may still run: fail closed, treat it as heavy.
        return {"level": UNESTIMATED, "label": "Can't estimate", "findings": [], "tables": [],
                "estimate": f"MySQL couldn't plan this query ({e}), so it is treated as heavy and needs approval."}
    if plan is None:
        return {"level": "fast", "label": "Fast", "estimate": "metadata statement", "findings": [], "tables": []}

    masked = runner._mask(checked)
    parsed = parse_plan(plan, masked)
    aliases = _aliases(masked)
    findings = [dict(zip(("severity", "title", "detail", "tip"), f)) for f in _text_findings(checked, masked)]

    tables, seen = [], set()
    for n in parsed["nodes"]:
        table = n["table"] or aliases.get(n["alias"] or "", n["alias"])
        schema = n["schema"] or split_location(database)[1]
        if not table or table.startswith("<") or not schema:
            continue
        facts = runner.table_facts(location(src_key, schema), table) if (schema, table) not in seen else None
        if facts:
            seen.add((schema, table))
            tables.append({**facts, "schema": schema})
        rows = facts["rows"] if facts else n["rows"]
        if n["access"] == "full_scan" and rows >= SMALL_TABLE:
            # A LIMIT that lets MySQL stop early makes a big-table scan cheap: warn, don't block.
            big = rows >= settings.HEALTH_WARN_ROWS and not parsed["early_stop"]
            sev = "danger" if big or n["inner_of_loop"] else "warn"
            cols = [c.split(".")[-1].strip("`") for c in n["filter_cols"]]
            existing = {ix["columns"][0] for ix in (facts or {}).get("indexes", [])}
            new_cols = [c for c in dict.fromkeys(cols) if c not in existing][:3]
            tip = (f"Add an index: CREATE INDEX idx_{table}_{'_'.join(new_cols)} ON {schema}.{table} "
                   f"({', '.join(new_cols)})" if new_cols else "Add a WHERE condition on an indexed column.")
            if n["inner_of_loop"]:
                findings.append({"severity": "danger", "title": f"Join reads all of {table} for every row",
                                 "detail": f"{table} (~{int(rows):,} rows) has no usable index for this join, "
                                           "so it is scanned once per row of the other table.",
                                 "tip": "Index the join column(s) of " + table + ", and check the ON condition."})
            else:
                if parsed["early_stop"] and parsed["examined"] < rows:
                    detail = (f"{table} has ~{int(rows):,} rows and no index is used, but MySQL stops after "
                              f"~{int(parsed['examined']):,} of them (your LIMIT, or the browser's row cap).")
                else:
                    detail = f"MySQL will read all ~{int(rows):,} rows of {table}."
                findings.append({"severity": sev, "title": f"Full table scan on {table}",
                                 "detail": detail, "tip": tip})
    for n in parsed["nodes"]:
        if n.get("no_condition") and n["rows"] >= settings.HEALTH_WARN_ROWS:
            findings.append({"severity": "danger", "title": "Join without an equality condition",
                             "detail": f"Every row of one table is paired with every row of the other "
                                       f"(~{int(n['rows']):,} combinations) before any filter is applied.",
                             "tip": "Join on matching columns (ON a.col = b.col). Ranges, <> or a missing ON "
                                    "make MySQL compare every pair."})
            break
    result_rows = parsed.get("result_rows")
    if result_rows and result_rows > settings.MAX_RESULT_ROWS:
        findings.append({"severity": "warn", "title": f"Returns ~{int(result_rows):,} rows",
                         "detail": f"More than the {settings.MAX_RESULT_ROWS:,} rows the browser can show, so it "
                                   "won't be displayed.",
                         "tip": "Aggregate (GROUP BY), filter (WHERE) or add a LIMIT. "
                                "Use Download to get every row as CSV or Excel."})
    elif result_rows and result_rows > settings.RESULT_HINT_ROWS:
        findings.append({"severity": "info", "title": f"Returns ~{int(result_rows):,} rows",
                         "detail": "A large result: it is shown 25 rows per page.",
                         "tip": "Download gets it as CSV or Excel. Aggregating is usually easier to read."})
    if (parsed["sort"] or parsed["temp"]) and parsed["examined"] >= BIG_SORT:
        findings.append({"severity": "warn", "title": "Large sort / temporary table",
                         "detail": "Sorting or grouping many rows needs a temporary table and extra memory.",
                         "tip": "An index matching the ORDER BY / GROUP BY columns lets MySQL skip the sort."})

    examined = parsed["examined"]
    level = ("fast" if examined < 100_000 else "moderate" if examined < settings.HEALTH_WARN_ROWS
             else "slow" if examined < settings.HEALTH_DANGER_ROWS else "choke")
    if any(f["severity"] == "danger" for f in findings) and LEVELS.index(level) < LEVELS.index("slow"):
        level = "slow"
    label, estimate = LABELS[level]
    order = {"danger": 0, "warn": 1, "info": 2}
    return {"level": level, "label": label, "estimate": estimate, "examined_rows": int(examined),
            "findings": sorted(findings, key=lambda f: order[f["severity"]]), "tables": tables,
            "result_rows": int(result_rows) if result_rows else None, "plan_format": parsed["format"], "mysql_version": plan.get("_mysql_version", ""),
            "plan": {k: v for k, v in plan.items() if k != "_mysql_version"}}


def _history(fp):
    runs = list(QueryRun.objects.filter(sql_hash=fp, ok=True).values_list("duration_ms", flat=True)[:5])
    return {"runs": len(runs), "avg_ms": int(sum(runs) / len(runs)) if runs else None}


def public(result):
    """What the browser gets (no raw plan)."""
    return {k: v for k, v in result.items() if k != "plan"}
