from .models import LEVELS, UNESTIMATED, Query, is_heavy


def nav(request):
    """Pending-approval count for the nav badge (approvers only)."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.has_perm("dash.approve_query"):
        return {}
    heavy = [lv for lv in LEVELS + [UNESTIMATED] if is_heavy(lv)]
    return {"pending_approvals": Query.objects.filter(status=Query.PENDING, health_level__in=heavy)
            .exclude(owner=user).count()}
