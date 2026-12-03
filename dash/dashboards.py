"""Who can see, build and change dashboards.

- Analysts and Approvers (dash.run_adhoc) create dashboards. A new dashboard is a draft: only
  its owner sees it until it is published.
- Only the owner (or staff) edits, publishes or deletes a dashboard. Others view it.
- Any saved query can be a widget. Light queries show results to everyone. A heavy query
  (needs approval) shows a "waiting for approval" placeholder until an approver approves it;
  the run gate in views.run_saved enforces this for every request, not only the page.
- You can only add widgets to a dashboard you can edit.
"""
from django.db.models import Max, Q

from .models import Dashboard, Query, Widget


def can_create(user):
    return user.has_perm("dash.run_adhoc")


def can_edit(user, board):
    return user.is_staff or (board.owner_id == user.id and can_create(user))


def visible(user):
    qs = Dashboard.objects.select_related("owner")
    return qs if user.is_staff else qs.filter(Q(published=True) | Q(owner=user))


def editable(user):
    """Dashboards this user may add widgets to (for the 'Add to dashboard' picker)."""
    if not can_create(user):
        return Dashboard.objects.none()
    return Dashboard.objects.all() if user.is_staff else Dashboard.objects.filter(owner=user)


def widgets_for(user, board, editing):
    """[(widget, runnable)] in order. runnable=False: heavy query waiting for approval (as of
    its last health check; the server re-checks when the widget loads)."""
    return [(w, w.kind == "text" or (not w.query.blocked and not w.query.archived_at))
            for w in board.widgets.select_related("query", "query__owner")]


def addable_queries(user):
    """Saved queries for the 'Add a widget' picker: the user's own first, then everyone else's."""
    return list(Query.objects.filter(archived_at__isnull=True).select_related("owner").order_by("name")[:1000])


def add_widget(board, query, width=3):
    pos = (board.widgets.aggregate(m=Max("position"))["m"] or 0) + 1
    widget = Widget.objects.create(dashboard=board, query=query, width=width, position=pos)
    board.save(update_fields=["updated"])
    return widget


def add_text(board, text, title="", width=6):
    pos = (board.widgets.aggregate(m=Max("position"))["m"] or 0) + 1
    widget = Widget.objects.create(dashboard=board, kind="text", text=text, title=title, width=width, position=pos)
    board.save(update_fields=["updated"])
    return widget


# ---------------------------------------------------------------- dashboard filters
def filter_choices(widgets):
    """Every {{ parameter }} used by the dashboard's queries: [{name, spec, used_by: [titles]}]."""
    from . import params
    out = {}
    for w in widgets:
        if w.kind != "query" or not w.query_id:
            continue
        specs = {s["name"]: s for s in params.clean_specs(w.query.params, w.query.sql)}
        for name, spec in specs.items():
            entry = out.setdefault(name, {"name": name, "spec": spec, "used_by": []})
            entry["used_by"].append(w.display_title)
    return list(out.values())


def filters_for(board, widgets):
    """The filters shown at the top: [{name, label, spec, used_by}] (only names some widget still uses)."""
    choices = {c["name"]: c for c in filter_choices(widgets)}
    out = []
    for f in board.filters or []:
        c = choices.get(f.get("name"))
        if c:
            out.append({**c, "label": f.get("label") or c["spec"].get("label") or c["name"]})
    return out


def clean_filters(post, board):
    """From the settings form: filter_<name>=on and filter_label_<name>=… for known parameter names."""
    names = [c["name"] for c in filter_choices(list(board.widgets.select_related("query")))]
    return [{"name": n, "label": post.get(f"filter_label_{n}", "")[:100]} for n in names if post.get(f"filter_{n}")]


def reorder(board, ids):
    """Apply a new widget order. Ignores ids that aren't on this dashboard."""
    mine = {w.pk: w for w in board.widgets.all()}
    order = [i for i in ids if i in mine] + [pk for pk in mine if pk not in ids]
    for pos, pk in enumerate(order):
        if mine[pk].position != pos:
            mine[pk].position = pos
            mine[pk].save(update_fields=["position"])
    board.save(update_fields=["updated"])
    from . import audit
    audit.log("dashboard.reorder", board, changes={"order": order})
