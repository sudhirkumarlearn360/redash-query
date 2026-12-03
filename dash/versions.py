"""Query version history: every save that changes the SQL or settings becomes a new numbered version."""
import difflib

from .audit import person_label
from .models import QueryVersion

FIELDS = ["name", "location", "sql", "params", "chart", "x_col", "y_col"]   # (group_col is display-only)


def snapshot(query):
    return {"name": query.name, "location": query.location, "sql": query.sql, "params": query.params or [],
            "chart": query.chart, "x_col": query.x_col, "y_col": query.y_col}


def latest(query):
    return query.versions.order_by("-number").first()


def record(query, user=None, note=""):
    """Add a version when something changed since the latest one. Call with the query row locked
    (the edit view does) so two saves can't take the same number."""
    last = latest(query)
    snap = snapshot(query)
    if last and all(getattr(last, f) == snap[f] for f in FIELDS):
        return last
    return QueryVersion.objects.create(query=query, query_name=query.name[:200], number=(last.number + 1) if last else 1,
                                       author=user if user is not None and user.pk else None,
                                       author_label=person_label(user) if user is not None else "", note=note[:200],
                                       **snap)


def diff(old_sql, new_sql):
    """Line diff for display: [(kind, text)] with kind = same | add | del | gap."""
    out = []
    lines = list(difflib.unified_diff((old_sql or "").splitlines(), (new_sql or "").splitlines(), lineterm="", n=3))
    for line in lines[2:]:                       # skip the ---/+++ header
        if line.startswith("@@"):
            out.append(("gap", "…"))
        elif line.startswith("+"):
            out.append(("add", line[1:]))
        elif line.startswith("-"):
            out.append(("del", line[1:]))
        else:
            out.append(("same", line[1:]))
    return out


def summary(old, new):
    """What changed between two versions, in words."""
    labels = {"name": "name", "location": "data source / database", "sql": "SQL", "params": "parameters",
              "chart": "chart", "x_col": "X column", "y_col": "Y column"}
    if old is None:
        return "first version"
    changed = [labels[f] for f in FIELDS if getattr(old, f) != getattr(new, f)]
    return ", ".join(changed) + " changed" if changed else "no change"
