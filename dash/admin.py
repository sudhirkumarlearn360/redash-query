from django.contrib import admin

from .models import Query, QueryAnalysis, QueryReview, QueryRun


@admin.register(Query)
class QueryAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "status", "approved_by", "on_dashboard", "updated"]
    list_filter = ["status", "on_dashboard"]
    # Approval state changes only through the approval workflow (maker-checker), never by hand.
    readonly_fields = ["status", "approved_hash", "approved_by", "approved_at", "review_note"]


@admin.register(QueryReview)
class QueryReviewAdmin(admin.ModelAdmin):
    list_display = ["created", "query", "action", "actor", "note"]

    def has_change_permission(self, request, obj=None):
        return False   # audit trail is append-only

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(QueryRun, list_display=["created", "user", "database", "ok", "rows", "duration_ms"])
admin.site.register(QueryAnalysis, list_display=["created", "source", "model", "database", "user"])
