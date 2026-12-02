from django.contrib import admin

from . import approvals
from .models import Dashboard, DownloadLog, Query, QueryAnalysis, QueryReview, QueryRun, Widget


@admin.register(Query)
class QueryAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "status", "approved_by", "updated"]
    list_filter = ["status"]
    # Approval state changes only through the approval workflow (maker-checker), never by hand.
    readonly_fields = ["status", "approved_hash", "approved_by", "approved_at", "review_note"]

    def get_readonly_fields(self, request, obj=None):
        # Owner is never chosen by hand (that would let an approver approve their own work).
        return self.readonly_fields + ["owner"]

    def save_model(self, request, obj, form, change):
        old_fp = Query.objects.get(pk=obj.pk).fingerprint if change else ""
        if not change:
            obj.owner = request.user
        super().save_model(request, obj, form, change)
        if change:
            approvals.on_saved(obj, old_fp, request.user)   # records the editor + resets approval
        else:
            approvals.on_created(obj, request.user)


@admin.register(QueryReview)
class QueryReviewAdmin(admin.ModelAdmin):
    list_display = ["created", "query", "action", "actor", "note"]

    def has_add_permission(self, request):
        return False   # entries are written only by the approval workflow

    def has_change_permission(self, request, obj=None):
        return False   # audit trail is append-only

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(QueryRun, list_display=["created", "user", "database", "ok", "rows", "duration_ms"])
admin.site.register(QueryAnalysis, list_display=["created", "source", "model", "database", "user"])


class WidgetInline(admin.TabularInline):
    model = Widget
    extra = 0
    raw_id_fields = ["query"]


@admin.register(Dashboard)
class DashboardAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "published", "updated"]
    list_filter = ["published"]
    search_fields = ["name", "description"]
    inlines = [WidgetInline]


@admin.register(DownloadLog)
class DownloadLogAdmin(admin.ModelAdmin):
    """Audit log: read-only."""
    list_display = ["created", "user", "fmt", "rows", "bytes", "ok", "query"]
    list_filter = ["fmt", "ok"]
    search_fields = ["sql", "user__username", "query__name"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
