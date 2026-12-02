from django import forms
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

from . import approvals, sso
from .models import (Dashboard, DownloadLog, LoginEvent, LoginLink, Query, QueryAnalysis, QueryReview, QueryRun,
                     SSOIdentity, Widget)

ROLES = ["Viewers", "Analysts", "Approvers"]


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


admin.site.register(QueryRun, list_display=["created", "user", "database", "ok", "rows", "duration_ms"],
                    search_fields=["user__username", "user__email", "sql"])
admin.site.register(QueryAnalysis, list_display=["created", "source", "model", "database", "user"],
                    search_fields=["user__username", "user__email"])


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
    search_fields = ["sql", "user__username", "user__email", "query__name"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# ---------------------------------------------------------------- people (Google sign-in only)
User = get_user_model()
admin.site.unregister(User)


class _EmailMixin:
    def clean_email(self):
        return sso.validate_email_for(self.cleaned_data.get("email"), self.instance)


class AddPersonForm(_EmailMixin, forms.ModelForm):
    """Adding someone = their Google Workspace email + a role. No password exists."""
    role = forms.ModelChoiceField(queryset=Group.objects.filter(name__in=ROLES).order_by("name"),
                                  help_text="Viewers: open dashboards and saved queries. Analysts: write and run "
                                            "SQL, build dashboards. Approvers: Analysts + approve heavy queries.")

    class Meta:
        model = User
        fields = ["email", "first_name", "last_name", "is_staff", "is_superuser"]
        help_texts = {"email": "Their company Google account. They sign in with Google; there is no password.",
                      "first_name": "Optional: filled in from Google at their first sign-in.",
                      "is_staff": "Can open this admin panel."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True


class ChangePersonForm(_EmailMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ["email", "first_name", "last_name", "is_active", "is_staff", "is_superuser",
                  "groups", "user_permissions"]
        help_texts = {"is_active": "Untick to turn their access off at once (they are signed out on their "
                                   "next click). Prefer this to deleting.",
                      "email": "Changing it unlinks their Google account; they link again at the next sign-in."}

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if not email:   # old accounts may have none; they just can't sign in until one is set
            return ""
        return sso.validate_email_for(email, self.instance)


class SSOIdentityInline(admin.StackedInline):
    model = SSOIdentity
    extra = 0
    max_num = 1
    can_delete = True
    readonly_fields = ["provider", "subject", "email", "hd", "created", "last_seen"]
    verbose_name_plural = "Linked Google account (delete to unlink)"

    def has_add_permission(self, request, obj=None):
        return False   # linked by the person's own first sign-in


class LinkedFilter(admin.SimpleListFilter):
    title = "Google linked"
    parameter_name = "linked"

    def lookups(self, request, model_admin):
        return [("yes", "Linked"), ("no", "Not yet")]

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(sso__isnull=False)
        if self.value() == "no":
            return queryset.filter(sso__isnull=True)
        return queryset


@admin.register(User)
class PersonAdmin(admin.ModelAdmin):
    list_display = ["name", "email", "roles", "is_active", "is_staff", "is_superuser", "google_linked", "last_login"]
    list_filter = ["groups", "is_active", "is_staff", LinkedFilter]
    search_fields = ["email", "first_name", "last_name", "username"]
    ordering = ["email", "username"]
    filter_horizontal = ["groups", "user_permissions"]
    actions = ["deactivate", "sign_out_everywhere"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("sso").prefetch_related("groups")

    def get_form(self, request, obj=None, **kwargs):
        kwargs["form"] = AddPersonForm if obj is None else ChangePersonForm
        return super().get_form(request, obj, **kwargs)

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return [(None, {"fields": ["email", "role", "first_name", "last_name", "is_staff", "is_superuser"]})]
        return [(None, {"fields": ["email", "first_name", "last_name", "username", "is_active"]}),
                ("Access", {"fields": ["groups", "is_staff", "is_superuser", "user_permissions"]}),
                ("Dates", {"fields": ["last_login", "date_joined"]})]

    def get_readonly_fields(self, request, obj=None):
        ro = ["username", "last_login", "date_joined"] if obj else []
        if not request.user.is_superuser:      # only superusers hand out superuser / direct permissions
            ro += ["is_superuser", "user_permissions"]
        return ro

    def get_inlines(self, request, obj):
        return [SSOIdentityInline] if obj else []

    def has_delete_permission(self, request, obj=None):
        return False   # queries, dashboards and audit rows would lose their owner: deactivate instead

    def has_change_permission(self, request, obj=None):
        # Only superusers may edit admin accounts (staff / superuser). Otherwise a staff member could
        # change an admin's email to an address they control and sign in as that admin.
        if obj is not None and (obj.is_superuser or obj.is_staff) and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)

    def _targets(self, request, queryset):
        """People this admin may act on: never themselves; only superusers act on admin accounts."""
        qs = queryset.exclude(pk=request.user.pk)
        if not request.user.is_superuser:
            qs = qs.filter(is_superuser=False, is_staff=False)
        return qs

    def save_model(self, request, obj, form, change):
        if not change:
            obj.username = obj.email.lower()
            obj.set_unusable_password()
        elif "email" in form.changed_data:
            if SSOIdentity.objects.filter(user=obj).delete()[0]:
                messages.warning(request, f"Email changed: {obj.email or 'their account'} must sign in with "
                                          "Google again to link the new account.")
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if not change:
            form.instance.groups.add(form.cleaned_data["role"])

    @admin.display(description="Name")
    def name(self, obj):
        return obj.get_full_name() or "—"

    @admin.display(description="Role")
    def roles(self, obj):
        return ", ".join(g.name for g in obj.groups.all()) or ("Superuser" if obj.is_superuser else "—")

    @admin.display(description="Google linked", boolean=True)
    def google_linked(self, obj):
        return hasattr(obj, "sso")

    def _skipped_note(self, queryset, done):
        skipped = queryset.count() - done
        return f" Skipped {skipped} (yourself, or admin accounts only a superuser can change)." if skipped else ""

    @admin.action(description="Turn off access (deactivate)", permissions=["change"])
    def deactivate(self, request, queryset):
        n = self._targets(request, queryset).update(is_active=False)
        self.message_user(request, f"Turned off access for {n} account(s). They are signed out on their next "
                                   f"click.{self._skipped_note(queryset, n)}")

    @admin.action(description="Sign out everywhere now", permissions=["change"])
    def sign_out_everywhere(self, request, queryset):
        targets = list(self._targets(request, queryset))
        for user in targets:
            sso.sign_out_everywhere(user)
            sso.record(request, LoginEvent.ADMIN_SIGNOUT, True, f"by:{request.user.pk}", user=user)
        self.message_user(request, f"Signed out {len(targets)} account(s) on every device."
                                   f"{self._skipped_note(queryset, len(targets))}")


class _ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LoginEvent)
class LoginEventAdmin(_ReadOnly):
    list_display = ["created", "method", "ok", "reason", "email", "user", "hd", "ip"]
    list_filter = ["method", "ok", "reason"]
    search_fields = ["email", "user__email", "user__username", "ip"]


@admin.register(LoginLink)
class LoginLinkAdmin(_ReadOnly):
    list_display = ["created", "user", "created_by", "expires_at", "used_at", "used_ip"]
    exclude = ["token_hash"]
