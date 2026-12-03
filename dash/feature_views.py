"""Query features: fork, archive/restore, favorites, version history, snippets, Format SQL, search."""
import re

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import approvals, audit, dashboards, datasources, params, runner, versions
from .models import Alert, AlertEvent, Dashboard, DataSource, Query, QueryVersion, Snippet, location, split_location
from .views import _is_analyst, _json_body, can_change


# ---------------------------------------------------------------- fork
@login_required
@require_POST
def fork(request, pk):
    """Copy any query into a new draft owned by me (no approval, no schedule)."""
    if not _is_analyst(request.user):
        return HttpResponseForbidden("You need Analyst rights to fork queries.")
    src = get_object_or_404(Query, pk=pk)
    with transaction.atomic():
        copy = Query.objects.create(name=f"Copy of {src.name}"[:200], owner=request.user, data_source=src.data_source,
                                    database=src.database, sql=src.sql, params=src.params, chart=src.chart,
                                    x_col=src.x_col, y_col=src.y_col)
        copy.tags.set(src.tags.all())
        approvals.on_created(copy, request.user)
        versions.record(copy, request.user, note=f"forked from #{src.pk} ({src.name})"[:200])
        audit.log("query.fork", copy, changes={"from": [src.pk, src.name]})
    messages.success(request, f"Forked “{src.name}”. This copy is yours to change.")
    return redirect("edit", copy.pk)


# ---------------------------------------------------------------- archive / restore (nothing is deleted)
def _set_archived(obj, user, archived):
    obj.archived_at = timezone.now() if archived else None
    obj.archived_by = user if archived else None
    obj.save(update_fields=["archived_at", "archived_by"])
    audit.log(f"{obj._meta.model_name}.{'archive' if archived else 'restore'}", obj)


@login_required
@require_POST
def archive_query(request, pk):
    q = get_object_or_404(Query, pk=pk)
    if not (can_change(request.user, q) and _is_analyst(request.user)):
        return HttpResponseForbidden("Only the owner (with Analyst rights) or an admin can archive this query.")
    restore = request.POST.get("restore") == "1"
    _set_archived(q, request.user, not restore)
    if restore:
        messages.success(request, f"Restored “{q.name}”.")
        return redirect("edit", q.pk)
    n = q.widgets.count()
    messages.success(request, f"Archived “{q.name}”." + (f" Its widget on {n} dashboard(s) shows “archived” until you "
                                                         "restore it." if n else "") + " Find it under Queries > Archived.")
    return redirect("queries")


@login_required
@require_POST
def archive_board(request, pk):
    board = get_object_or_404(Dashboard, pk=pk)
    if not dashboards.can_edit(request.user, board):
        return HttpResponseForbidden("Only the owner or an admin can archive this dashboard.")
    restore = request.POST.get("restore") == "1"
    _set_archived(board, request.user, not restore)
    messages.success(request, f"{'Restored' if restore else 'Archived'} “{board.name}”."
                     + ("" if restore else " Find it under Dashboards > Archived."))
    return redirect("board", board.pk) if restore else redirect("dashboards")


# ---------------------------------------------------------------- favorites
@login_required
@require_POST
def favorite(request):
    body = _json_body(request) or {}
    kind, pk = body.get("kind"), body.get("id")
    if kind == "query":
        obj = Query.objects.filter(pk=pk).first()
    elif kind == "dashboard":
        obj = dashboards.visible(request.user).filter(pk=pk).first()
    else:
        obj = None
    if obj is None or not str(pk).isdigit():
        return JsonResponse({"error": "Not found."}, status=404)
    if obj.favorited_by.filter(pk=request.user.pk).exists():
        obj.favorited_by.remove(request.user)
        on = False
    else:
        obj.favorited_by.add(request.user)
        on = True
    return JsonResponse({"ok": True, "favorite": on})


# ---------------------------------------------------------------- version history
@login_required
def versions_page(request, pk):
    q = get_object_or_404(Query, pk=pk)
    vs = list(q.versions.select_related("author"))
    nums = [v.number for v in vs]
    b = int(request.GET["b"]) if request.GET.get("b", "").isdigit() and int(request.GET["b"]) in nums else (nums[0] if nums else None)
    a = int(request.GET["a"]) if request.GET.get("a", "").isdigit() and int(request.GET["a"]) in nums else None
    if a is None and b is not None:
        older = [n for n in nums if n < b]
        a = older[0] if older else b
    by = {v.number: v for v in vs}
    for i, v in enumerate(vs):
        v.summary = versions.summary(vs[i + 1] if i + 1 < len(vs) else None, v)
    left, right = by.get(a), by.get(b)
    return render(request, "dash/versions.html", {
        "q": q, "versions": vs, "a": a, "b": b, "left": left, "right": right,
        "lines": versions.diff(left.sql, right.sql) if left and right else [],
        "can_restore": can_change(request.user, q) and _is_analyst(request.user) and not q.archived_at,
        "current": vs[0].number if vs else None,
    })


@login_required
@require_POST
def restore_version(request, pk, number):
    q = get_object_or_404(Query, pk=pk)
    if not (can_change(request.user, q) and _is_analyst(request.user)) or q.archived_at:
        return HttpResponseForbidden("Only the owner or an admin can restore versions (and not while archived).")
    v = get_object_or_404(QueryVersion, query=q, number=number)
    key, database = split_location(v.location)
    source = None
    if key:
        source = DataSource.objects.filter(pk=int(key[1:]) if key[1:].isdigit() else -1, active=True).first()
        if source is None:
            messages.error(request, "That version used a data source that is switched off now.")
            return redirect("query_versions", q.pk)
    with transaction.atomic():
        q = Query.objects.select_for_update().get(pk=q.pk)
        old_fp = q.fingerprint
        q.name, q.sql, q.params, q.chart, q.x_col, q.y_col = v.name, v.sql, v.params, v.chart, v.x_col, v.y_col
        q.data_source, q.database = source, database
        q.save()
        approvals.on_saved(q, old_fp, request.user)          # a heavy query needs approval again
        versions.record(q, request.user, note=f"restored version {v.number}")
    messages.success(request, f"Restored version {v.number} as a new version."
                     + (" It needs approval again before it runs." if q.blocked else ""))
    return redirect("edit", q.pk)


# ---------------------------------------------------------------- snippets
class SnippetForm(forms.ModelForm):
    class Meta:
        model = Snippet
        fields = ["trigger", "description", "sql"]
        widgets = {"sql": forms.Textarea(attrs={"rows": 6, "spellcheck": "false"})}

    def clean_sql(self):
        sql = self.cleaned_data["sql"]
        if len(sql) > 20000:
            raise forms.ValidationError("Keep snippets under 20,000 characters.")
        return sql


def _can_edit_snippet(user, snippet):
    return user.is_staff or snippet.author_id == user.pk


@login_required
def snippets_page(request, pk=None):
    if not _is_analyst(request.user):
        return HttpResponseForbidden("Snippets are for Analysts.")
    snippet = get_object_or_404(Snippet, pk=pk) if pk else None
    if snippet and not _can_edit_snippet(request.user, snippet):
        return HttpResponseForbidden("Only its author or an admin can change this snippet.")
    form = SnippetForm(request.POST or None, instance=snippet)
    if request.method == "POST":
        if request.POST.get("delete") == "1" and snippet:
            audit.log("snippet.delete", snippet, changes={"deleted": {"trigger": snippet.trigger, "sql": snippet.sql}})
            snippet.delete()
            messages.success(request, "Snippet deleted.")
            return redirect("snippets")
        if form.is_valid():
            obj = form.save(commit=False)
            if not obj.author_id:
                obj.author = request.user
            obj.save()
            audit.log("snippet.save", obj, changes={"trigger": obj.trigger, "sql": obj.sql})
            messages.success(request, f"Saved snippet “{obj.trigger}”. In the editor, type it and press Tab.")
            return redirect("snippets")
    items = Snippet.objects.select_related("author")
    for s in items:
        s.editable = _can_edit_snippet(request.user, s)
    return render(request, "dash/snippets.html", {"form": form, "snippet": snippet, "items": items})


@login_required
def snippets_api(request):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    return JsonResponse([{"trigger": s.trigger, "description": s.description, "sql": s.sql}
                         for s in Snippet.objects.all()[:500]], safe=False)


# ---------------------------------------------------------------- Format SQL
@login_required
@require_POST
def format_sql(request):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    import sqlparse
    sql = (_json_body(request) or {}).get("sql", "")
    if len(sql) > 200000:
        return JsonResponse({"error": "Too long to format."}, status=400)
    # {{ parameters }} aren't SQL: protect them from the formatter, then put them back unchanged.
    keep = []

    def hide(m):
        keep.append(m.group(0))
        return f"__sdparam{len(keep) - 1}__"
    hidden = params.PLACEHOLDER.sub(hide, sql)
    out = sqlparse.format(hidden, reindent=True, keyword_case="upper", indent_width=2, use_space_around_operators=True)
    out = re.sub(r"__sdparam(\d+)__", lambda m: keep[int(m.group(1))], out)
    return JsonResponse({"sql": out.strip() + ("\n" if sql.endswith("\n") else "")})


# ---------------------------------------------------------------- search everywhere (Ctrl/Cmd+K)
def _rank(name, term):
    """Exact name first, then names starting with the term, then the rest; alphabetical within."""
    low, t = name.lower(), term.lower()
    return (low != t, not low.startswith(t), not any(w.startswith(t) for w in low.split()), low)


@login_required
def search(request):
    term = request.GET.get("q", "").strip()[:100]
    out = {"queries": [], "dashboards": [], "snippets": [], "tables": []}
    if len(term) < 2:
        return JsonResponse(out)
    want = set(request.GET.get("kinds", "queries,dashboards,snippets,tables").split(","))
    if "queries" in want:
        qs = Query.objects.filter(archived_at__isnull=True).filter(Q(name__icontains=term) | Q(tags__name=term.lower()))
        if request.GET.get("sql") == "1":
            qs = qs | Query.objects.filter(archived_at__isnull=True, sql__icontains=term)
        found = sorted(qs.select_related("owner").distinct()[:40], key=lambda q: _rank(q.name, term))[:8]
        out["queries"] = [{"id": q.pk, "name": q.name, "url": f"/query/{q.pk}/", "owner": audit.person_label(q.owner)}
                          for q in found]
    if "dashboards" in want:
        bs = dashboards.visible(request.user).filter(archived_at__isnull=True).filter(
            Q(name__icontains=term) | Q(description__icontains=term) | Q(tags__name=term.lower()))
        out["dashboards"] = [{"id": b.pk, "name": b.name, "url": f"/dashboards/{b.pk}/"}
                             for b in sorted(bs.distinct()[:40], key=lambda b: _rank(b.name, term))[:8]]
    if _is_analyst(request.user):
        if "snippets" in want:
            out["snippets"] = [{"trigger": s.trigger, "description": s.description, "url": f"/snippets/{s.pk}/"}
                               for s in Snippet.objects.filter(Q(trigger__icontains=term) | Q(description__icontains=term))[:5]]
        db = request.GET.get("db", "")
        if "tables" in want and db:
            try:
                src = datasources.resolve(request.GET.get("source") or None)
                if db not in runner.list_databases(source=src.key):
                    raise runner.QueryError("not an allowed database")
                tables = runner.schema(location(src.key, db))
                hits = [t for t in tables if term.lower() in t.lower()][:8]
                out["tables"] = [{"name": t, "db": db, "source": src.key} for t in hits]
            except (datasources.SourceError, runner.QueryError):
                pass
    return JsonResponse(out)



# ---------------------------------------------------------------- scheduled refresh
@login_required
@require_POST
def set_schedule(request, pk):
    from datetime import time as dtime
    from django.contrib.auth.models import AnonymousUser
    from . import scheduler
    q = get_object_or_404(Query, pk=pk)
    if not (_is_analyst(request.user) and can_change(request.user, q)) or q.archived_at:
        return HttpResponseForbidden("Only the owner or an admin can schedule this query.")
    kind = request.POST.get("schedule", "")
    if kind not in dict(Query.SCHEDULES):
        kind = ""
    at = None
    if kind in ("daily", "weekly"):
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", request.POST.get("time", "08:00").strip())
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            messages.error(request, "Pick a time like 08:30.")
            return redirect("edit", q.pk)
        at = dtime(int(m.group(1)), int(m.group(2)))
    day = request.POST.get("day", "0")
    day = int(day) if day.isdigit() and int(day) <= 6 else 0
    if kind:
        if params.found(q.sql) and params.bind_defaults(q) is None:
            messages.error(request, "Give every parameter a default value first: scheduled runs use the defaults.")
            return redirect("edit", q.pk)
        verdict, health = approvals.gate(AnonymousUser(), q.sql, q.location, allow_override=False,
                                         bound=params.bind_defaults(q))
        if verdict == approvals.NEEDS_APPROVAL:
            messages.error(request, f"Heavy query ({health['label']}): it can be scheduled once an approver approves it.")
            return redirect("edit", q.pk)
    q.schedule, q.schedule_time, q.schedule_day = kind, at, day if kind == "weekly" else None
    q.next_run_at = scheduler.query_next(q) if kind else None
    q.schedule_error = ""
    q.save(update_fields=["schedule", "schedule_time", "schedule_day", "next_run_at", "schedule_error"])
    if kind:
        when = timezone.localtime(q.next_run_at).strftime("%a %d %b, %H:%M")
        messages.success(request, f"Scheduled: {q.get_schedule_display().rstrip('…').rstrip(' at').rstrip(' on')}. "
                                  f"Next run {when}. The scheduler service must be running.")
    else:
        messages.success(request, "Schedule turned off.")
    return redirect("edit", q.pk)


# ---------------------------------------------------------------- alerts
class AlertForm(forms.ModelForm):
    class Meta:
        model = Alert
        fields = ["name", "query", "column", "op", "value", "notify", "rearm_minutes", "emails", "slack_urls", "active"]
        widgets = {"emails": forms.TextInput(attrs={"placeholder": "a@careers360.com, b@careers360.com"}),
                   "slack_urls": forms.Textarea(attrs={"rows": 2, "placeholder": "https://hooks.slack.com/services/…"})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["query"].queryset = Query.objects.filter(archived_at__isnull=True).order_by("name")
        if user is not None and not user.is_staff:     # webhooks can point anywhere in Slack: Admins only
            self.fields["slack_urls"].disabled = True
            self.fields["slack_urls"].help_text = "Only an Admin can add Slack webhooks."

    def clean_emails(self):
        try:
            return ", ".join(alerts_mod().parse_emails(self.cleaned_data["emails"]))
        except alerts_mod().AlertSetupError as e:
            raise forms.ValidationError(str(e))

    def clean_slack_urls(self):
        try:
            return "\n".join(alerts_mod().parse_slack(self.cleaned_data["slack_urls"]))
        except alerts_mod().AlertSetupError as e:
            raise forms.ValidationError(str(e))

    def clean(self):
        data = super().clean()
        if not data.get("emails") and not data.get("slack_urls"):
            raise forms.ValidationError("Add at least one email address or Slack webhook.")
        if data.get("op") not in ("changed", "no_rows") and not (data.get("value") or "").strip():
            self.add_error("value", "Enter the value to compare with.")
        return data


def alerts_mod():
    from . import alerts
    return alerts


def _can_edit_alert(user, alert):
    return user.is_staff or alert.owner_id == user.pk


@login_required
def alerts_page(request, pk=None):
    if not _is_analyst(request.user):
        return HttpResponseForbidden("Alerts are for Analysts.")
    alert = get_object_or_404(Alert, pk=pk) if pk else None
    if alert and not _can_edit_alert(request.user, alert):
        return HttpResponseForbidden("Only its owner or an admin can change this alert.")
    initial = {}
    if not alert and request.GET.get("query", "").isdigit():
        initial = {"query": int(request.GET["query"]), "name": ""}
    form = AlertForm(request.POST or None, instance=alert, initial=initial, user=request.user)
    if request.method == "POST":
        action = request.POST.get("action", "save")
        if alert and action == "delete":
            alert.delete()                          # audit-logged by the signal (alert.delete)
            messages.success(request, "Alert deleted. Its history is kept.")
            return redirect("alerts")
        if alert and action == "test":
            from django.core.cache import cache
            if not cache.add(f"sd:alert-test:{request.user.pk}", 1, 60):       # one test a minute per person
                messages.error(request, "You sent a test less than a minute ago. Try again shortly.")
                return redirect("alert_edit", alert.pk)
            audit.log("alert.test", alert)
            sent = alerts_mod().send(alert, f"Test from Simple Dash: alert “{alert.name}” can reach you.")
            ok = sent and all(v == "sent" for v in sent.values())
            (messages.success if ok else messages.error)(
                request, "Test message: " + ", ".join(f"{k} {v}" for k, v in sent.items()) if sent else "No recipients.")
            return redirect("alert_edit", alert.pk)
        if form.is_valid():
            obj = form.save(commit=False)
            if not obj.owner_id:
                obj.owner = request.user
            obj.save()
            note = "" if obj.query.schedule else " Note: its query has no schedule yet, so it isn't checked until you schedule it."
            messages.success(request, f"Saved alert “{obj.name}”.{note}")
            return redirect("alerts")
    items = Alert.objects.select_related("query", "owner")
    return render(request, "dash/alerts.html", {
        "form": form, "alert": alert, "items": items,
        "events": alert.events.all()[:20] if alert else AlertEvent.objects.select_related("alert")[:20]})


# ---------------------------------------------------------------- embed one widget in another page
def embed_widget(request, wid):
    """Just one chart, for an <iframe> on another site listed in EMBED_ALLOWED_ORIGINS. Viewers must be
    signed in to Simple Dash (session cookie; works for pages on the same site, e.g. *.careers360.com).
    Normal permissions apply: the dashboard must be visible to them; heavy unapproved queries don't run."""
    import json
    from django.conf import settings
    from .models import Widget
    ctx = {"need_login": not request.user.is_authenticated, "site_url": settings.SITE_URL}
    w = None
    if request.user.is_authenticated:
        # Nothing about the widget (not even its title) reaches the page unless this person may see it.
        w = (Widget.objects.select_related("query", "dashboard")
             .filter(pk=wid, kind="query", dashboard__in=dashboards.visible(request.user),
                     dashboard__archived_at__isnull=True).first())
        ctx["missing"] = w is None
    if w is not None:
        ctx["w"] = w
        try:
            values = json.loads(request.GET.get("f") or "{}")
        except ValueError:
            values = {}
        names = set(w.query.param_name_list)
        ctx["values"] = json.dumps({k: v for k, v in values.items() if k in names} if isinstance(values, dict) else {})
        ctx["blocked"] = w.query.blocked or bool(w.query.archived_at)
    resp = render(request, "dash/embed.html", ctx)
    resp.embed_allowed = True
    resp.xframe_options_exempt = bool(settings.EMBED_ALLOWED_ORIGINS)     # otherwise stays DENY
    return resp
