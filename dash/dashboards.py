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
    return [(w, not w.query.blocked and not w.query.archived_at)
            for w in board.widgets.select_related("query", "query__owner")]


def addable_queries(user):
    """Saved queries for the 'Add a widget' picker: the user's own first, then everyone else's."""
    return list(Query.objects.filter(archived_at__isnull=True).select_related("owner").order_by("name")[:1000])


def add_widget(board, query, width=3):
    pos = (board.widgets.aggregate(m=Max("position"))["m"] or 0) + 1
    widget = Widget.objects.create(dashboard=board, query=query, width=width, position=pos)
    board.save(update_fields=["updated"])
    return widget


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
