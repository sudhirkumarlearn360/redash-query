"""Query parameters: {{ name }} in the SQL, filled in by the person running it (or a dashboard filter).

Values are NEVER pasted into the SQL text. Each placeholder becomes a bound parameter (%s) that the
MySQL driver escapes, so a value like  ' OR 1=1 --  is just a string to compare against.

    WHERE created_at >= {{ period.start }} AND created_at < {{ period.end }} + INTERVAL 1 DAY
      AND city = {{ city }}            -- or '{{ city }}' (Redash style): the quotes are absorbed

Types: text, number, date, daterange (use .start / .end), dropdown (fixed options).
Date defaults may be tokens resolved when the query runs: today, yesterday, last_7_days, last_30_days,
this_month, last_month, this_year - so scheduled refreshes and dashboards stay current.
Approval covers the SQL as written (any values); the health check uses the actual values.
"""
import re
from datetime import date, timedelta

from django.utils import timezone

NAME = r"[A-Za-z_][A-Za-z0-9_]{0,40}"
PLACEHOLDER = re.compile(r"\{\{\s*(" + NAME + r")(?:\.(start|end))?\s*\}\}")
TYPES = {"text": "Text", "number": "Number", "date": "Date", "daterange": "Date range", "dropdown": "Dropdown"}
DATE_TOKENS = {"today": "Today", "yesterday": "Yesterday"}
RANGE_TOKENS = {"today": "Today", "yesterday": "Yesterday", "last_7_days": "Last 7 days",
                "last_30_days": "Last 30 days", "this_month": "This month", "last_month": "Last month",
                "this_year": "This year"}
MAX_TEXT = 1000
MAX_PARAMS = 30


class ParamError(ValueError):
    pass


# ---------------------------------------------------------------- reading the SQL
def _segments(sql):
    """Split SQL into (kind, text): kind is code, string or comment (MySQL lexing rules)."""
    out, i, n, start = [], 0, len(sql), 0

    def push(kind, a, b):
        if b > a:
            out.append((kind, sql[a:b]))

    while i < n:
        c = sql[i]
        if c in "'\"":
            push("code", start, i)
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            push("string", i, j + 1)
            i = start = j + 1
        elif c == "`":
            push("code", start, i)
            j = sql.find("`", i + 1)
            j = n - 1 if j < 0 else j
            push("ident", i, j + 1)                  # `name`: a parameter may never go in here
            i = start = j + 1
        elif c == "#" or (sql.startswith("--", i) and (i + 2 >= n or sql[i + 2].isspace())):
            push("code", start, i)
            j = sql.find("\n", i)
            j = n if j < 0 else j
            push("comment", i, j)
            i = start = j
        elif sql.startswith("/*", i):
            push("code", start, i)
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            push("comment", i, j)
            i = start = j
        else:
            i += 1
    push("code", start, n)
    return out


def found(sql):
    """Placeholders actually used (outside comments), in order: [(name, part)] with part None/start/end."""
    seen = []
    for kind, text in _segments(sql or ""):
        if kind == "comment":
            continue
        for m in PLACEHOLDER.finditer(text):
            if (m.group(1), m.group(2)) not in seen:
                seen.append((m.group(1), m.group(2)))
    return seen


def names(sql):
    out = []
    for name, _ in found(sql):
        if name not in out:
            out.append(name)
    return out


# ---------------------------------------------------------------- definitions (stored on the query)
def clean_specs(raw, sql):
    """Validate the parameter definitions an author saved; add plain text ones for new names."""
    if not isinstance(raw, list):
        raw = []
    by_name = {}
    for spec in raw[:MAX_PARAMS]:
        if not isinstance(spec, dict) or not re.fullmatch(NAME, str(spec.get("name", ""))):
            continue
        kind = spec.get("type") if spec.get("type") in TYPES else "text"
        clean = {"name": spec["name"], "type": kind, "label": str(spec.get("label") or "")[:100]}
        if kind == "dropdown":
            options = [str(o)[:200] for o in (spec.get("options") or []) if str(o).strip()][:200]
            clean["options"] = options
        default = spec.get("default")
        if default not in (None, ""):
            try:
                resolve(clean, default)            # a default must itself be a valid value
                clean["default"] = default
            except ParamError:
                pass
        by_name[clean["name"]] = clean
    used = names(sql)
    used_parts = {n for n, part in found(sql) if part}
    out = []
    for name in used:
        spec = by_name.get(name) or {"name": name, "type": "daterange" if name in used_parts else "text", "label": ""}
        out.append(spec)
    return out


# ---------------------------------------------------------------- values
def _date(value):
    value = str(value).strip()
    today = timezone.localdate()
    if value == "today":
        return today
    if value == "yesterday":
        return today - timedelta(days=1)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ParamError(f"“{value}” isn't a date (use YYYY-MM-DD).")


def _range(value):
    today = timezone.localdate()
    if isinstance(value, str):
        token = value.strip()
        first = today.replace(day=1)
        tokens = {
            "today": (today, today), "yesterday": (today - timedelta(days=1),) * 2,
            "last_7_days": (today - timedelta(days=6), today), "last_30_days": (today - timedelta(days=29), today),
            "this_month": (first, today), "last_month": ((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1)),
            "this_year": (today.replace(month=1, day=1), today),
        }
        if token in tokens:
            return tokens[token]
        raise ParamError(f"Unknown date range “{token}”.")
    if isinstance(value, dict):
        start, end = _date(value.get("start", "")), _date(value.get("end", ""))
        if end < start:
            raise ParamError("The date range ends before it starts.")
        return start, end
    raise ParamError("Pick a date range.")


def resolve(spec, value):
    """One value, checked against its type. Dates become date objects, ranges (start, end)."""
    kind = spec.get("type", "text")
    label = spec.get("label") or spec["name"]
    if kind == "number":
        text = str(value).strip()
        if not re.fullmatch(r"-?\d+(\.\d+)?", text):
            raise ParamError(f"“{label}” must be a number.")
        return int(text) if "." not in text else float(text)
    if kind == "date":
        return _date(value)
    if kind == "daterange":
        return _range(value)
    if kind == "dropdown":
        if str(value) not in spec.get("options", []):
            raise ParamError(f"Pick one of the options for “{label}”.")
        return str(value)
    text = str(value)
    if len(text) > MAX_TEXT:
        raise ParamError(f"“{label}” is too long (max {MAX_TEXT} characters).")
    return text


def values_for(specs, given):
    """Resolved values for every defined parameter: given value, else default, else an error."""
    given = given if isinstance(given, dict) else {}
    out = {}
    for spec in specs:
        raw = given.get(spec["name"])
        if raw in (None, "") or raw == {}:
            raw = spec.get("default")
        if raw in (None, "") or raw == {}:
            raise ParamError(f"Fill in “{spec.get('label') or spec['name']}”.")
        out[spec["name"]] = resolve(spec, raw)
    return out


def display(values):
    """JSON-friendly copy of resolved values (for logs and cache keys)."""
    out = {}
    for k, v in values.items():
        if isinstance(v, tuple):
            out[k] = {"start": v[0].isoformat(), "end": v[1].isoformat()}
        elif isinstance(v, date):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------- binding
def bind(sql, specs, given):
    """SQL with {{ }} -> (sql with %s, args, shown values). No placeholders: (sql, None, {}) unchanged."""
    if not found(sql):
        return sql, None, {}
    specs = clean_specs(specs, sql)
    values = values_for(specs, given)
    kinds = {s["name"]: s["type"] for s in specs}
    args, parts = [], []

    def value_of(name, part):
        v = values[name]
        if kinds[name] == "daterange":
            if not part:
                raise ParamError(f"Use {{{{ {name}.start }}}} and {{{{ {name}.end }}}} for the date range “{name}”.")
            return v[0] if part == "start" else v[1]
        if part:
            raise ParamError(f"“{name}” isn't a date range: write {{{{ {name} }}}}.")
        return v

    for kind, text in _segments(sql):
        if kind == "string":
            inner = text[1:-1]
            m = PLACEHOLDER.fullmatch(inner.strip())
            if m:                                   # '{{ city }}': the whole literal is the value
                args.append(value_of(m.group(1), m.group(2)))
                parts.append("%s")
                continue
            if PLACEHOLDER.search(inner):
                raise ParamError("A {{ parameter }} inside a longer text isn't allowed (it would be pasted into "
                                 "the SQL). Use CONCAT('%', {{ name }}, '%') instead.")
            parts.append(text.replace("%", "%%"))
        elif kind == "ident":
            if PLACEHOLDER.search(text):
                raise ParamError("A {{ parameter }} can't be a table or column name (inside `backticks`): "
                                 "parameters are values only.")
            parts.append(text.replace("%", "%%"))
        elif kind == "code":
            pos = 0
            for m in PLACEHOLDER.finditer(text):
                parts.append(text[pos:m.start()].replace("%", "%%"))
                args.append(value_of(m.group(1), m.group(2)))
                parts.append("%s")
                pos = m.end()
            parts.append(text[pos:].replace("%", "%%"))
        else:
            parts.append(text.replace("%", "%%"))
    return "".join(parts), args, display(values)


def bind_defaults(query):
    """A saved query's SQL bound with its default values -> bind() result, or None when some parameter
    has no default (then nothing can be planned until someone fills it in)."""
    try:
        return bind(query.sql, query.params, {})
    except ParamError:
        return None
