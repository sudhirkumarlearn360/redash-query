from .models import Query


def nav(request):
    """Pending-approval count for the nav badge (approvers only)."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.has_perm("dash.approve_query"):
        return {}
    return {"pending_approvals": Query.objects.filter(status=Query.PENDING).exclude(owner=user).count()}
