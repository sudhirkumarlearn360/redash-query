"""Audit log: who changed what. Kept forever (AuditLog rows can't be edited or deleted).

Changes are recorded from model signals, so every path is covered: the app, the admin panel,
server commands and the shell. The middleware tells the log who is acting and from where;
commands use `acting()`. Code that writes one clear entry itself (role changes, ownership
transfer) wraps its saves in `quiet()` so the low-level signals don't add duplicates.
"""
import contextvars
from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save

_context = contextvars.ContextVar("sd_audit_context", default=None)
_quiet = contextvars.ContextVar("sd_audit_quiet", default=False)


# ---------------------------------------------------------------- who is acting
class AuditContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _context.set({"request": request,
                              "source": "admin" if request.path.startswith("/admin/") else "web"})
        try:
            return self.get_response(request)
        finally:
            _context.reset(token)


@contextmanager
def acting(actor=None, label="", source="command"):
    """For server commands and scripts: `with audit.acting(label="system:ops"): ...`"""
    token = _context.set({"actor": actor, "label": label, "source": source})
    try:
        yield
    finally:
        _context.reset(token)


@contextmanager
def quiet():
    token = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(token)


def person_label(user):
    if user is None:
        return ""
    return user.email or user.username or f"user #{user.pk}"


def _who():
    ctx = _context.get() or {}
    actor, label, ip = ctx.get("actor"), ctx.get("label", ""), None
    request = ctx.get("request")
    if request is not None:
        from .sso import client_ip
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            actor = user
        ip = client_ip(request)
    return actor, label or person_label(actor) or "system", ip, ctx.get("source", "system")


def _plain(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def log(action, target=None, target_type="", target_label="", changes=None, target_id=None):
    from .models import AuditLog
    actor, label, ip, source = _who()
    if target is not None:
        target_type = target_type or target._meta.model_name
        target_id = target.pk if target_id is None else target_id
        target_label = target_label or _label(target)
    AuditLog.objects.create(
        actor=actor if actor is not None and getattr(actor, "pk", None) else None, actor_label=label[:254],
        action=action[:40], target_type=target_type[:20], target_id=str(target_id or "")[:40],
        target_label=(target_label or "")[:254], changes={k: _plain_deep(v) for k, v in (changes or {}).items()},
        ip=ip, source=source)


def _plain_deep(v):
    if isinstance(v, (list, tuple)):
        return [_plain_deep(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain_deep(x) for k, x in v.items()}
    return _plain(v)


def _label(obj):
    name = obj._meta.model_name
    if name == "user":
        return person_label(obj)
    if name == "widget":
        try:
            return f"{obj.dashboard.name} › {obj.title or (obj.query.name if obj.query_id else 'text')}"
        except Exception:             # parent already gone (cascade delete)
            return f"widget #{obj.pk}"
    return getattr(obj, "name", "") or f"{name} #{obj.pk}"


# ---------------------------------------------------------------- what is tracked
SECRET_FIELDS = {"password_encrypted", "slack_urls"}   # logged as "changed", never the value


def _models():
    from .models import Alert, Dashboard, DataSource, Query, Widget
    return {
        Alert: ("alert", ["name", "query_id", "column", "op", "value", "notify", "emails", "slack_urls", "active",
                          "owner_id"]),
        DataSource: ("datasource", ["name", "host", "port", "user", "password_encrypted", "default_database",
                                    "allowed_databases", "active"]),
        get_user_model(): ("user", ["username", "email", "first_name", "last_name", "is_active", "is_staff",
                                    "is_superuser"]),
        Query: ("query", ["name", "data_source_id", "database", "sql", "params", "chart", "x_col", "y_col", "group_col",
                          "owner_id", "status", "approved_by_id", "schedule", "schedule_time", "schedule_day"]),
        Dashboard: ("dashboard", ["name", "description", "owner_id", "published", "auto_refresh", "filters"]),
        Widget: ("widget", ["dashboard_id", "kind", "query_id", "title", "text", "chart", "x_col", "y_col", "group_col",
                            "width"]),
    }


def _snapshot(obj, fields):
    return {f: _plain(getattr(obj, f, None)) for f in fields}


def _before_save(sender, instance, raw=False, update_fields=None, **kwargs):
    kind, fields = _models()[sender]
    instance._audit_old = None
    if raw or instance._state.adding or not instance.pk:
        return
    tracked = {f.removesuffix("_id") for f in fields} | set(fields)
    if update_fields is not None and not set(update_fields) & tracked:
        return                       # e.g. last_login on sign-in, widget position on reorder
    instance._audit_old = sender._default_manager.filter(pk=instance.pk).values(*fields).first()


def _after_save(sender, instance, created, raw=False, **kwargs):
    if raw or _quiet.get():
        return
    kind, fields = _models()[sender]
    if created:
        log(f"{kind}.add", instance, changes={k: v for k, v in _snapshot(instance, fields).items()
                                              if v not in (None, "", False) and k not in SECRET_FIELDS})
        return
    old = getattr(instance, "_audit_old", None)
    if not old:
        return
    new = _snapshot(instance, fields)
    diff = {f: [_plain(old.get(f)), new[f]] for f in fields if _plain(old.get(f)) != new[f]}
    for f in SECRET_FIELDS & set(diff):
        diff["password" if f == "password_encrypted" else f] = ["(hidden)", "changed"]
        if f == "password_encrypted":
            del diff[f]
    if not diff:
        return
    action = f"{kind}.change"
    if kind == "user" and set(diff) == {"is_active"}:
        action = "user.activate" if new["is_active"] else "user.deactivate"
    elif kind == "dashboard" and set(diff) == {"published"}:
        action = "dashboard.publish" if new["published"] else "dashboard.unpublish"
    log(action, instance, changes=diff)


def _after_delete(sender, instance, **kwargs):
    if _quiet.get():
        return
    kind, fields = _models()[sender]
    log(f"{kind}.delete", instance, changes={"deleted": {k: v for k, v in _snapshot(instance, fields).items()
                                                          if k not in SECRET_FIELDS}})


def _groups_changed(sender, instance, action, reverse, pk_set, **kwargs):
    if _quiet.get() or action not in ("post_add", "post_remove", "post_clear"):
        return
    from django.contrib.auth.models import Group
    User = get_user_model()
    verb = {"post_add": "added", "post_remove": "removed", "post_clear": "cleared"}[action]
    if not reverse:                       # user.groups.add(...)
        names = sorted(Group.objects.filter(pk__in=pk_set or []).values_list("name", flat=True))
        log("user.groups", instance, changes={verb: names or ["all"]})
    else:                                 # group.user_set.add(...)
        for user in User.objects.filter(pk__in=pk_set or []):
            log("user.groups", user, changes={verb: [instance.name]})


def _review_added(sender, instance, created, raw=False, **kwargs):
    if raw or not created or instance.action == "edited":   # edits are already logged as query.change
        return
    log(f"approval.{instance.action}", target_type="query", target_id=instance.query_id,
        target_label=instance.query_name, changes={"note": instance.note} if instance.note else {})


def _identity(sender, instance, created=None, raw=False, **kwargs):
    if raw or _quiet.get():
        return
    if created is False:
        return
    verb = "user.link_google" if created else "user.unlink_google"
    log(verb, target_type="user", target_id=instance.user_id,
        target_label=instance.email, changes={"google_account": instance.email, "workspace": instance.hd})


def connect():
    from .models import QueryReview, SSOIdentity
    User = get_user_model()
    for model in _models():
        pre_save.connect(_before_save, sender=model, dispatch_uid=f"audit-pre-{model._meta.label}")
        post_save.connect(_after_save, sender=model, dispatch_uid=f"audit-post-{model._meta.label}")
        post_delete.connect(_after_delete, sender=model, dispatch_uid=f"audit-del-{model._meta.label}")
    m2m_changed.connect(_groups_changed, sender=User.groups.through, dispatch_uid="audit-groups")
    post_save.connect(_review_added, sender=QueryReview, dispatch_uid="audit-review")
    post_save.connect(_identity, sender=SSOIdentity, dispatch_uid="audit-identity-add")
    post_delete.connect(_identity, sender=SSOIdentity, dispatch_uid="audit-identity-del")
