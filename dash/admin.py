import json

from django import forms
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.template.response import TemplateResponse
from django.utils.html import format_html

from . import approvals, datasources, roles, sso
from .models import (Alert, AlertEvent, AuditLog, Dashboard, DataSource, DownloadLog, LoginEvent, LoginLink, Query,
                     QueryAnalysis, QueryReview, QueryRun, SSOIdentity, Widget)


class _OwnerDeletes:
    """Everyone else archives in the app; only the Owner may hard-delete here (and that is audit-logged)."""

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_delete_permission(request, obj)


@admin.register(Query)
class QueryAdmin(_OwnerDeletes, admin.ModelAdmin):
    list_display = ["name", "owner", "status", "approved_by", "updated"]
    list_select_related = ["owner", "approved_by"]
    list_filter = ["status"]
    search_fields = ["name", "sql", "owner__email"]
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


class WidgetInline(admin.TabularInline):
    model = Widget
    extra = 0
    raw_id_fields = ["query"]


@admin.register(Dashboard)
class DashboardAdmin(_OwnerDeletes, admin.ModelAdmin):
    list_display = ["name", "owner", "published", "updated"]
    list_select_related = ["owner"]
    list_filter = ["published"]
    search_fields = ["name", "description"]
    inlines = [WidgetInline]


# ---------------------------------------------------------------- data sources
class DataSourceForm(forms.ModelForm):
    password = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                               help_text="Stored encrypted. Leave empty to keep the current password.")

    class Meta:
        model = DataSource
        fields = ["name", "host", "port", "user", "password", "default_database", "allowed_databases", "active"]

    def clean(self):
        data = super().clean()
        if not self.instance.use_env:
            for field in ("host", "user"):
                if not data.get(field):
                    self.add_error(field, "Required.")
            # Never send the stored password to a different server or login: pointing a source at a
            # new host would otherwise hand that host the saved password.
            moved = {"host", "port", "user"} & set(self.changed_data)
            if self.instance.pk and moved and self.instance.password_encrypted and not data.get("password"):
                self.add_error("password", "Re-enter the password when you change the host, port or user.")
        return data


@admin.register(DataSource)
class DataSourceAdmin(admin.ModelAdmin):
    """MySQL servers people may query. Owner and Admins manage them; passwords are never shown again."""
    form = DataSourceForm
    list_display = ["name", "where", "default_database", "active", "queries"]
    actions = ["test_connection"]

    def get_fields(self, request, obj=None):
        if obj and obj.use_env:
            return ["name", "where", "note"]
        return ["name", "host", "port", "user", "password", "default_database", "allowed_databases", "active"]

    def get_readonly_fields(self, request, obj=None):
        return ["name", "where", "note"] if obj and obj.use_env else []

    def has_delete_permission(self, request, obj=None):
        return False      # queries and logs refer to it: switch it off instead

    @admin.display(description="Login and server")
    def where(self, obj):
        return datasources.describe(obj)

    @admin.display(description="")
    def note(self, obj):
        return "This source reads MYSQL_HOST / MYSQL_USER / MYSQL_PASSWORD from .env. Change it there."

    @admin.display(description="Queries")
    def queries(self, obj):
        return Query.objects.filter(data_source__isnull=True).count() if obj.use_env else obj.query_set.count()

    def save_model(self, request, obj, form, change):
        raw = form.cleaned_data.get("password")
        if raw:
            obj.password_encrypted = datasources.encrypt(raw)
        super().save_model(request, obj, form, change)

    @admin.action(description="Test connection", permissions=["view"])
    def test_connection(self, request, queryset):
        for src in queryset:
            try:
                info = datasources.test_connection(src)
                level = messages.WARNING if info["warning"] else messages.SUCCESS
                self.message_user(request, f"{src.name}: connected ({info['version']}, {info['databases']} databases)"
                                           + (f". Warning: {info['warning']}" if info["warning"] else ""), level)
            except Exception as e:                    # noqa: BLE001 - show any failure to the admin
                self.message_user(request, f"{src.name}: {e}", messages.ERROR)


# ---------------------------------------------------------------- logs: read-only, never deleted
class _ReadOnly(admin.ModelAdmin):
    """Logs are kept forever: nobody (not even the Owner) can add, change or delete them here."""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditLog)
class AuditLogAdmin(_ReadOnly):
    list_display = ["created", "actor_label", "action", "target_type", "target_label", "summary", "source", "ip"]
    # Date filter by ranges (works on MySQL without time-zone tables; date_hierarchy would not).
    list_filter = [("created", admin.DateFieldListFilter), "action", "target_type", "source"]
    search_fields = ["actor_label", "target_label", "action", "target_id"]
    readonly_fields = ["created", "actor_label", "actor", "action", "target_type", "target_id", "target_label",
                       "changes_pretty", "source", "ip"]
    fields = readonly_fields

    @admin.display(description="Changes")
    def summary(self, obj):
        text = json.dumps(obj.changes, ensure_ascii=False)
        return text if len(text) <= 120 else text[:117] + "…"

    @admin.display(description="Changes")
    def changes_pretty(self, obj):
        return format_html("<pre style='white-space:pre-wrap;margin:0'>{}</pre>",
                           json.dumps(obj.changes, indent=2, ensure_ascii=False))


@admin.register(QueryReview)
class QueryReviewAdmin(_ReadOnly):
    list_display = ["created", "query_title", "action", "actor", "note"]
    list_select_related = ["query", "actor"]
    list_filter = ["action"]
    search_fields = ["query_name", "note", "actor__email"]

    @admin.display(description="Query")
    def query_title(self, obj):
        return obj.query or f"{obj.query_name} (deleted)"


@admin.register(QueryRun)
class QueryRunAdmin(_ReadOnly):
    list_display = ["created", "user", "database", "ok", "rows", "duration_ms", "override"]
    list_select_related = ["user"]
    list_filter = ["ok", "override"]
    search_fields = ["user__username", "user__email", "sql"]


@admin.register(QueryAnalysis)
class QueryAnalysisAdmin(_ReadOnly):
    list_display = ["created", "source", "model", "database", "user"]
    list_select_related = ["user"]
    search_fields = ["user__username", "user__email"]


@admin.register(DownloadLog)
class DownloadLogAdmin(_ReadOnly):
    list_display = ["created", "user", "fmt", "rows", "bytes", "ok", "query"]
    list_select_related = ["user", "query"]
    list_filter = ["fmt", "ok"]
    search_fields = ["sql", "user__username", "user__email", "query__name"]


@admin.register(AlertEvent)
class AlertEventAdmin(_ReadOnly):
    list_display = ["created", "alert_name", "state", "value", "delivered"]
    list_filter = ["state"]
    search_fields = ["alert_name", "message"]


@admin.register(Alert)
class AlertAdmin(_OwnerDeletes, admin.ModelAdmin):
    list_display = ["name", "query", "op", "value", "state", "active", "owner"]
    list_filter = ["state", "active"]
    list_select_related = ["query", "owner"]
    exclude = ["slack_urls"]                  # webhook URLs are secrets: change them on the Alerts page
    readonly_fields = ["state", "last_value", "last_checked_at", "last_notified_at"]


@admin.register(LoginEvent)
class LoginEventAdmin(_ReadOnly):
    list_display = ["created", "method", "ok", "reason", "email", "user", "hd", "ip"]
    list_select_related = ["user"]
    list_filter = ["method", "ok", "reason"]
    search_fields = ["email", "user__email", "user__username", "ip"]


@admin.register(LoginLink)
class LoginLinkAdmin(_ReadOnly):
    list_display = ["created", "user", "created_by", "expires_at", "used_at", "used_ip"]
    list_select_related = ["user"]
    exclude = ["token_hash"]


# ---------------------------------------------------------------- roles (Groups): defined in code
admin.site.unregister(Group)


@admin.register(Group)
class RoleGroupAdmin(_ReadOnly):
    """The four roles are fixed in code (dash/roles.py). Change people's roles under Users."""
    list_display = ["name", "what_they_can_do", "members"]
    fields = ["name", "what_they_can_do", "members"]
    readonly_fields = fields

    def get_queryset(self, request):
        return super().get_queryset(request).filter(name__in=roles.GROUPS.values())

    @admin.display(description="What they can do")
    def what_they_can_do(self, obj):
        role = roles.GROUP_ROLE.get(obj.name)
        text = roles.DESCRIPTIONS.get(role, "")
        return text + (" The Owner is in this group too." if role == roles.ADMIN else "")

    @admin.display(description="People")
    def members(self, obj):
        return obj.user_set.filter(is_active=True).count()


# ---------------------------------------------------------------- people (Google sign-in only)
User = get_user_model()
admin.site.unregister(User)


class _PersonForm(forms.ModelForm):
    """Base: the Role choices depend on who is editing (set by PersonAdmin.get_form)."""
    role = forms.ChoiceField(required=False)
    allowed_roles = []          # filled per request
    role_editable = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.role_editable:
            self.fields.pop("role", None)
            return
        current = roles.role_of(self.instance) if self.instance.pk else None
        self.fields["role"].choices = [("", "— choose —")] + [(r, roles.LABELS[r]) for r in self.allowed_roles]
        self.fields["role"].required = True
        self.fields["role"].initial = current
        self.fields["role"].help_text = " ".join(f"{roles.LABELS[r]}: {roles.DESCRIPTIONS[r]}"
                                                 for r in self.allowed_roles)

    def clean_role(self):
        role = self.cleaned_data.get("role")
        if self.role_editable and role not in self.allowed_roles:       # never trust the posted value
            raise forms.ValidationError("You can't give this role.")
        return role


class AddPersonForm(_PersonForm):
    """Adding someone = their Google Workspace email + a role. No password exists."""

    class Meta:
        model = User
        fields = ["email", "first_name", "last_name"]
        help_texts = {"email": "Their company Google account. They sign in with Google; there is no password.",
                      "first_name": "Optional: filled in from Google at their first sign-in."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True

    def clean_email(self):
        return sso.validate_email_for(self.cleaned_data.get("email"), self.instance)


class ChangePersonForm(_PersonForm):
    class Meta:
        model = User
        fields = ["email", "first_name", "last_name", "is_active"]
        help_texts = {"is_active": "Untick to turn their access off at once (they are signed out on their "
                                   "next click). People are never deleted.",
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


class RoleFilter(admin.SimpleListFilter):
    title = "role"
    parameter_name = "role"

    def lookups(self, request, model_admin):
        return [(r, roles.LABELS[r]) for r in roles.ORDER] + [("none", "No role")]

    def queryset(self, request, queryset):
        v = self.value()
        if v == roles.OWNER:
            return queryset.filter(is_superuser=True)
        if v in roles.GROUPS:
            higher = [roles.GROUPS[r] for r in roles.ORDER[1:roles.ORDER.index(v)]]
            return (queryset.filter(is_superuser=False, groups__name=roles.GROUPS[v])
                    .exclude(groups__name__in=higher).distinct())
        if v == "none":
            return queryset.filter(is_superuser=False).exclude(groups__name__in=roles.GROUPS.values())
        return queryset


@admin.register(User)
class PersonAdmin(admin.ModelAdmin):
    list_display = ["name", "email", "role_badge", "is_active", "google_linked", "last_login"]
    list_filter = [RoleFilter, "is_active", LinkedFilter]
    search_fields = ["email", "first_name", "last_name", "username"]
    ordering = ["-is_superuser", "-is_staff", "email", "username"]
    actions = ["turn_off_access", "turn_on_access", "sign_out_everywhere", "transfer_ownership"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("sso").prefetch_related("groups")

    # -- who may do what (rules live in dash/roles.py) --
    def has_add_permission(self, request):
        return bool(roles.assignable_roles(request.user)) and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.pk != request.user.pk and not roles.can_manage(request.user, obj):
            return False            # e.g. an Admin looking at the Owner or another Admin: view only
        return super().has_change_permission(request, obj) or (obj is not None and obj.pk == request.user.pk
                                                               and request.user.is_staff)

    def has_delete_permission(self, request, obj=None):
        return False   # queries, dashboards and logs would lose their owner: turn access off instead

    def _role_editable(self, request, obj):
        return obj is None or roles.can_manage(request.user, obj)

    def get_form(self, request, obj=None, **kwargs):
        kwargs["form"] = AddPersonForm if obj is None else ChangePersonForm
        form = super().get_form(request, obj, **kwargs)
        return type(form.__name__, (form,), {"allowed_roles": roles.assignable_roles(request.user),
                                             "role_editable": self._role_editable(request, obj)})

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return [(None, {"fields": ["email", "role", "first_name", "last_name"]})]
        editable = self._role_editable(request, obj)
        main = ["email", "first_name", "last_name", "username"]
        access = ["role", "is_active"] if editable else ["role_label", "active_label"]
        return [(None, {"fields": main}), ("Access", {"fields": access}),
                ("Dates", {"fields": ["last_login", "date_joined"]})]

    def get_readonly_fields(self, request, obj=None):
        return ["username", "role_label", "active_label", "last_login", "date_joined"] if obj else []

    def get_inlines(self, request, obj):
        return [SSOIdentityInline] if obj else []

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
        role = form.cleaned_data.get("role")
        if role and role != roles.role_of(form.instance):
            try:
                roles.set_role(form.instance, role, actor=request.user)     # checks again, logs the change
            except roles.RoleError as e:
                messages.error(request, str(e))

    # -- list columns --
    @admin.display(description="Name")
    def name(self, obj):
        return obj.get_full_name() or "—"

    @admin.display(description="Role", ordering="-is_superuser")
    def role_badge(self, obj):
        role = roles.role_of(obj)
        return format_html('<b><svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" '
                           'style="vertical-align:-1px;margin-right:3px"><path d="M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 '
                           '5.8 21l1.2-6.8-5-4.9 6.9-1z"/></svg>Owner</b>') if role == roles.OWNER else roles.label(role)

    @admin.display(description="Role")
    def role_label(self, obj):
        return roles.label(roles.role_of(obj))

    @admin.display(description="Active", boolean=True)
    def active_label(self, obj):
        return obj.is_active

    @admin.display(description="Google linked", boolean=True)
    def google_linked(self, obj):
        return hasattr(obj, "sso")

    # -- actions --
    def _split(self, request, queryset):
        allowed = [u for u in queryset if roles.can_manage(request.user, u)]
        return allowed, queryset.count() - len(allowed)

    def _done(self, request, text, skipped):
        if skipped:
            text += f" Skipped {skipped}: yourself, the Owner, or people your role can't manage."
        self.message_user(request, text, messages.SUCCESS if not skipped else messages.WARNING)

    @admin.action(description="Turn off access", permissions=["change"])
    def turn_off_access(self, request, queryset):
        people, skipped = self._split(request, queryset)
        for u in people:
            if u.is_active:
                u.is_active = False
                u.save(update_fields=["is_active"])                 # logged as user.deactivate
        self._done(request, f"Turned off access for {len(people)} account(s). They are signed out on their "
                            "next click.", skipped)

    @admin.action(description="Turn on access", permissions=["change"])
    def turn_on_access(self, request, queryset):
        people, skipped = self._split(request, queryset)
        for u in people:
            if not u.is_active:
                u.is_active = True
                u.save(update_fields=["is_active"])
        self._done(request, f"Turned on access for {len(people)} account(s).", skipped)

    @admin.action(description="Sign out everywhere now", permissions=["change"])
    def sign_out_everywhere(self, request, queryset):
        people, skipped = self._split(request, queryset)
        for u in people:
            sso.sign_out_everywhere(u)                               # logged as user.signout_all
            sso.record(request, LoginEvent.ADMIN_SIGNOUT, True, f"by:{request.user.pk}", user=u)
        self._done(request, f"Signed out {len(people)} account(s) on every device.", skipped)

    @admin.action(description="Transfer ownership to this Admin…", permissions=["transfer"])
    def transfer_ownership(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Select exactly one Admin to become the new Owner.", messages.ERROR)
            return None
        target = queryset.first()
        if request.POST.get("confirm") == "yes":
            try:
                roles.transfer_ownership(target, actor=request.user)
            except roles.RoleError as e:
                self.message_user(request, str(e), messages.ERROR)
                return None
            self.message_user(request, f"{target.email or target.username} is now the Owner. You are an Admin.")
            return None
        problem = None
        if roles.role_of(target) != roles.ADMIN or not target.is_active:
            problem = "Ownership can only go to an active Admin. Make them an Admin first."
        return TemplateResponse(request, "admin/dash/transfer_ownership.html", {
            **self.admin_site.each_context(request), "title": "Transfer ownership", "target": target,
            "problem": problem, "opts": self.model._meta, "action": "transfer_ownership"})

    def has_transfer_permission(self, request):
        return roles.role_of(request.user) == roles.OWNER
