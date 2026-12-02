from .models import LEVELS, UNESTIMATED, Query, is_heavy


def nav(request):
    """Pending-approval count for the nav badge (approvers only)."""
    from django.conf import settings
    from . import export
    user = getattr(request, "user", None)
    can_download = bool(user and user.is_authenticated and user.has_perm("dash.download_data"))
    limits = {"sd_limits": {"limitRows": settings.LIMIT_ROWS, "hintRows": settings.RESULT_HINT_ROWS,
                            "capRows": settings.MAX_RESULT_ROWS,
                            "download": export.available_formats() if can_download else []},
              "can_download": can_download}
    if not user or not user.is_authenticated or not user.has_perm("dash.approve_query"):
        return limits
    heavy = [lv for lv in LEVELS + [UNESTIMATED] if is_heavy(lv)]
    return {**limits, "pending_approvals": Query.objects.filter(status=Query.PENDING, health_level__in=heavy)
            .exclude(owner=user).count()}
