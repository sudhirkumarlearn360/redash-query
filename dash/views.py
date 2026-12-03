import hashlib
import json
import os
import tempfile
import time
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.utils import timezone
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import ai, analyzer, approvals, dashboards, datasources, export, params, runner, versions
from .models import LEVELS, UNESTIMATED, Dashboard, DownloadLog, Query, QueryAnalysis, QueryReview, QueryRun, Widget, \
    fingerprint, is_heavy
from .models import Tag, location, split_location

SCOPES = [("all", "All"), ("mine", "My"), ("others", "Others"), ("fav", "Favorites"), ("archived", "Archived")]
HEAVY_LEVELS = [lv for lv in LEVELS + [UNESTIMATED] if is_heavy(lv)]
APPROVAL_FILTERS = [("", "Any"), ("needs", "Needs approval"), ("pending", "Pending"), ("approved", "Approved"),
                    ("rejected", "Rejected"), ("free", "No approval needed")]


def _json_body(request):
    """Request JSON as a dict, or None when it isn't valid JSON object."""
    try:
        body = json.loads(request.body or "{}")
    except (ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _where(source, database):
    """The location (data source + database) for request values, or raise runner.QueryError."""
    try:
        return datasources.location_for(source or None, database or "")
    except datasources.SourceError as e:
        raise runner.QueryError(str(e), "config")


def _bind(sql, specs, values):
    """params.bind() -> (bound, None) or (None, JsonResponse 400)."""
    try:
        return params.bind(sql, specs, values), None
    except params.ParamError as e:
        return None, JsonResponse({"error": str(e), "code": "params"}, status=400)


def _saved_values(request):
    """Parameter values for a saved query: ?p=<json> on GET, {"params": {...}} on POST."""
    raw = request.GET.get("p")
    if raw:
        try:
            values = json.loads(raw)
            return values if isinstance(values, dict) else {}
        except ValueError:
            return {}
    body = _json_body(request) if request.method == "POST" else None
    return (body or {}).get("params") if isinstance((body or {}).get("params"), dict) else {}


def _unavailable(health=None):
    """The database couldn't be reached to check the query: say so (503), don't run anything."""
    return JsonResponse({"error": "Couldn't reach the database to check this query. Try again in a moment.",
                         "code": "unavailable", "health": analyzer.public(health) if health else None}, status=503)


def _too_large(e, health):
    """413 with a hint instead of a silently cut table."""
    return JsonResponse({"error": str(e), "code": "too_large", "reason": e.reason,
                         "cap": settings.MAX_RESULT_ROWS, "cap_mb": settings.MAX_RESULT_MB,
                         "limit_rows": settings.LIMIT_ROWS, "health": health}, status=413)


def _int(value, default=None):
    """Lenient int for form/JSON input: bad values become `default` instead of a 500."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class QueryForm(forms.ModelForm):
    class Meta:
        model = Query
        fields = ["name", "data_source", "database", "sql", "params", "chart", "x_col", "y_col", "group_col"]
        widgets = {
            "sql": forms.Textarea(attrs={"rows": 10, "spellcheck": "false"}),
            "database": forms.HiddenInput(),
            "data_source": forms.HiddenInput(),
            "params": forms.HiddenInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # No browser 'required' check on SQL: the textarea is hidden behind the code editor, and a
        # failed check on a hidden field silently blocks Save. The server validates it instead.
        self.fields["sql"].widget.use_required_attribute = lambda initial: False

    def clean_sql(self):
        try:
            runner.check_sql(self.cleaned_data["sql"])
        except runner.QueryError as e:
            raise forms.ValidationError(str(e))
        return self.cleaned_data["sql"]

    def clean_data_source(self):
        src = self.cleaned_data.get("data_source")
        if src is not None and not src.active:
            raise forms.ValidationError("This data source is switched off.")
        return None if src is not None and src.use_env else src      # Default is stored as empty

    def clean(self):
        data = super().clean()
        if "sql" in data:            # definitions for exactly the {{ names }} the SQL uses
            data["params"] = params.clean_specs(data.get("params"), data["sql"])
        return data


def _result(fn, *args):
    try:
        return JsonResponse(fn(*args), safe=False)
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)


def _scope(request, qs, user_field):
    """Filter a queryset by ?scope=all|mine|others|fav|archived and ?tag= (archived items only in 'archived')."""
    scope = request.GET.get("scope", "all")
    if hasattr(qs.model, "archived_at"):
        qs = qs.filter(archived_at__isnull=scope != "archived")
    if scope == "mine":
        qs = qs.filter(**{user_field: request.user})
    elif scope == "others":
        qs = qs.exclude(**{user_field: request.user})
    elif scope == "fav" and hasattr(qs.model, "favorited_by"):
        qs = qs.filter(favorited_by=request.user)
    tag = request.GET.get("tag", "").strip().lower()
    if tag and hasattr(qs.model, "tags"):
        qs = qs.filter(tags__name=tag)
    return scope, qs


@login_required
def databases(request):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    try:
        src = datasources.resolve(request.GET.get("source") or None)
    except datasources.SourceError as e:
        return JsonResponse({"error": str(e)}, status=400)
    return _result(lambda: runner.list_databases(request.GET.get("refresh") == "1", source=src.key))


@login_required
def schema(request, db):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    refresh = request.GET.get("refresh") == "1"
    try:
        src = datasources.resolve(request.GET.get("source") or None)
        if db not in runner.list_databases(refresh, source=src.key):
            return JsonResponse({"error": "Unknown database"}, status=404)
    except (datasources.SourceError, runner.QueryError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    return _result(runner.schema, location(src.key, db), refresh)


class DashboardForm(forms.ModelForm):
    class Meta:
        model = Dashboard
        fields = ["name", "description", "auto_refresh"]


class WidgetForm(forms.ModelForm):
    class Meta:
        model = Widget
        fields = ["title", "chart", "x_col", "y_col", "group_col", "width"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        q = self.instance.query
        self.fields["chart"].choices = [("", f"Query default ({q.get_chart_display()})")] + Query.CHARTS
        for name, default in (("title", q.name), ("x_col", q.x_col), ("y_col", q.y_col), ("group_col", q.group_col)):
            self.fields[name].widget.attrs["placeholder"] = default or "query default"


class TextWidgetForm(forms.ModelForm):
    class Meta:
        model = Widget
        fields = ["title", "text", "width"]
        widgets = {"text": forms.Textarea(attrs={"rows": 6, "placeholder": "## Heading\nSome **notes** and a [link](https://…)"})}

    def clean_text(self):
        text = self.cleaned_data["text"]
        if len(text) > 20000:
            raise forms.ValidationError("Keep text boxes under 20,000 characters.")
        return text


# ---------------------------------------------------------------- dashboards
@login_required
def dashboard_list(request):
    scope, qs = _scope(request, dashboards.visible(request.user), "owner")
    search = request.GET.get("q", "").strip()
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(description__icontains=search))
    page = Paginator(qs.annotate(n_widgets=Count("widgets", distinct=True)).prefetch_related("tags")
                     .order_by("-published", "name").distinct(), 48).get_page(request.GET.get("page"))
    return render(request, "dash/dashboards.html", {
        "page": page, "scope": scope, "scopes": SCOPES, "search": search, "tag": request.GET.get("tag", ""),
        "favs": set(request.user.favorite_dashboards.values_list("pk", flat=True)),
        "all_tags": Tag.objects.filter(dashboards__archived_at__isnull=True).distinct()[:40],
        "can_create": dashboards.can_create(request.user)})


@login_required
@require_POST
def dashboard_new(request):
    if not dashboards.can_create(request.user):
        return HttpResponseForbidden("You need Analyst rights to create dashboards.")
    name = request.POST.get("name", "").strip()[:200] or "Untitled dashboard"
    board = Dashboard.objects.create(name=name, owner=request.user)
    messages.success(request, f"Created “{board.name}”. Add widgets, then publish it so others can see it.")
    return redirect(f"{reverse('board', args=[board.pk])}?edit=1")


def _board(request, pk, edit=False):
    """The dashboard if this user may see it (and edit it, when edit=True); else None."""
    board = get_object_or_404(dashboards.visible(request.user), pk=pk)
    can_edit = dashboards.can_edit(request.user, board)
    if board.archived_at and not can_edit:
        raise Http404("This dashboard is archived.")
    if edit and not can_edit:
        return None
    return board


@login_required
def board(request, pk):
    board = _board(request, pk)
    can_edit = dashboards.can_edit(request.user, board)
    editing = can_edit and request.GET.get("edit") == "1"
    widgets = dashboards.widgets_for(request.user, board, editing)
    return render(request, "dash/board.html", {
        "board": board, "can_edit": can_edit, "editing": editing,
        "widgets": [(w, ok, ((TextWidgetForm if w.kind == "text" else WidgetForm)(instance=w, prefix=f"w{w.pk}")
                             if editing else None)) for w, ok in widgets],
        "filters": dashboards.filters_for(board, [w for w, ok in widgets]),
        "filter_choices": dashboards.filter_choices([w for w, ok in widgets]) if editing else [],
        "form": DashboardForm(instance=board) if editing else None,
        "addable": dashboards.addable_queries(request.user) if editing else [],
        "widths": Widget.WIDTHS,
        "is_fav": board.favorited_by.filter(pk=request.user.pk).exists(),
        "site_url": settings.SITE_URL, "embed_ok": bool(settings.EMBED_ALLOWED_ORIGINS),
        "range_tokens": params.RANGE_TOKENS,
        "tags_text": ", ".join(board.tags.values_list("name", flat=True)),
    })


def _back(board, editing=True):
    return redirect(f"{reverse('board', args=[board.pk])}{'?edit=1' if editing else ''}")


@login_required
@require_POST
def board_update(request, pk):
    board = _board(request, pk, edit=True)
    if board is None:
        return HttpResponseForbidden("Only the owner can change this dashboard.")
    form = DashboardForm(request.POST, instance=board)
    if form.is_valid():
        form.save()
        board.tags.set(Tag.for_text(request.POST.get("tags", "")))
        board.filters = dashboards.clean_filters(request.POST, board)
        from . import scheduler
        board.next_run_at = scheduler.board_next(board)          # auto-refresh also runs on the server
        board.save(update_fields=["next_run_at", "filters"])
        messages.success(request, "Dashboard settings saved.")
    else:
        messages.error(request, "Couldn't save: " + "; ".join(e for errs in form.errors.values() for e in errs))
    return _back(board)


@login_required
@require_POST
def board_publish(request, pk):
    board = _board(request, pk, edit=True)
    if board is None:
        return HttpResponseForbidden("Only the owner can publish this dashboard.")
    board.published = request.POST.get("published") == "1"
    board.save(update_fields=["published", "updated"])
    if board.published:
        blocked = [w for w in board.widgets.select_related("query") if w.query.blocked]
        messages.success(request, "Published: everyone can open this dashboard now." + (
            f" {len(blocked)} heavy widget(s) wait for approval before they show results." if blocked else ""))
    else:
        messages.info(request, "Back to draft: only you can see this dashboard.")
    return _back(board, editing=request.POST.get("editing") == "1")


@login_required
@require_POST
def board_delete(request, pk):
    board = _board(request, pk, edit=True)
    if board is None:
        return HttpResponseForbidden("Only the owner can delete this dashboard.")
    from . import feature_views as fv
    return fv.archive_board(request, pk)               # nothing is deleted: archive instead


@login_required
@require_POST
def widget_add(request, pk):
    board = _board(request, pk, edit=True)
    if board is None:
        return HttpResponseForbidden("Only the owner can change this dashboard.")
    width = _int(request.POST.get("width"), 3)
    if request.POST.get("kind") == "text":
        text = request.POST.get("text", "")[:20000]
        if not text.strip():
            messages.error(request, "Write something for the text box.")
            return _back(board)
        dashboards.add_text(board, text, request.POST.get("title", "")[:200], width if width in dict(Widget.WIDTHS) else 6)
        messages.success(request, "Added a text box.")
        return _back(board)
    query = Query.objects.filter(pk=_int(request.POST.get("query"), 0), archived_at__isnull=True).first()
    if query is None:
        messages.error(request, "Pick a saved query.")
        return _back(board)
    dashboards.add_widget(board, query, width if width in dict(Widget.WIDTHS) else 3)
    messages.success(request, f"Added “{query.name}”." + (" It is a heavy query: it shows results once an "
                                                         "approver approves it." if query.blocked else ""))
    return _back(board)


def _widget(request, pk, wid):
    board = _board(request, pk, edit=True)
    if board is None:
        return None, None
    return board, get_object_or_404(Widget, pk=wid, dashboard=board)   # widget must belong to this board


@login_required
@require_POST
def widget_update(request, pk, wid):
    board, widget = _widget(request, pk, wid)
    if board is None:
        return HttpResponseForbidden("Only the owner can change this dashboard.")
    form_class = TextWidgetForm if widget.kind == "text" else WidgetForm
    form = form_class(request.POST, instance=widget, prefix=f"w{widget.pk}")
    if form.is_valid():
        form.save()
        board.save(update_fields=["updated"])
        messages.success(request, f"Saved “{widget.display_title}”.")
    else:
        messages.error(request, "Couldn't save the widget.")
    return redirect(f"{reverse('board', args=[board.pk])}?edit=1#w{widget.pk}")


@login_required
@require_POST
def widget_remove(request, pk, wid):
    board, widget = _widget(request, pk, wid)
    if board is None:
        return HttpResponseForbidden("Only the owner can change this dashboard.")
    title = widget.display_title
    widget.delete()
    board.save(update_fields=["updated"])
    messages.success(request, f"Removed “{title}” from the dashboard. The query itself is unchanged.")
    return _back(board)


@login_required
@require_POST
def board_reorder(request, pk):
    board = _board(request, pk, edit=True)
    if board is None:
        return JsonResponse({"error": "Only the owner can change this dashboard."}, status=403)
    body = _json_body(request)
    try:
        order = body.get("order") if body is not None else None
        if not isinstance(order, list):
            raise ValueError
        ids = [int(i) for i in order][:500]
    except (TypeError, ValueError):       # JSONDecodeError is a ValueError
        return JsonResponse({"error": "Send {\"order\": [widget ids]}."}, status=400)
    dashboards.reorder(board, ids)
    return JsonResponse({"ok": True})


@login_required
@require_POST
def add_to_dashboard(request, pk):
    """From the query editor: put this query on an existing dashboard, or on a new one."""
    query = get_object_or_404(Query, pk=pk)
    if not dashboards.can_create(request.user):
        return HttpResponseForbidden("You can't add this query to a dashboard.")
    target = request.POST.get("dashboard", "")
    if target == "new":
        name = request.POST.get("new_name", "").strip()[:200]
        if not name:
            messages.error(request, "Give the new dashboard a name.")
            return redirect("edit", pk)
        board = Dashboard.objects.create(name=name, owner=request.user)
    else:
        board = dashboards.editable(request.user).filter(pk=_int(target, 0)).first()
        if board is None:
            messages.error(request, "Pick one of your dashboards.")
            return redirect("edit", pk)
    width = _int(request.POST.get("width"), 3)
    dashboards.add_widget(board, query, width if width in dict(Widget.WIDTHS) else 3)
    note = " It is a heavy query: it shows once an approver approves it." if query.blocked else ""
    note += "" if board.published else " The dashboard is a draft: publish it so others can see it."
    messages.success(request, f"Added to “{board.name}”.{note}")
    return redirect("edit", pk)


@login_required
def query_list(request):
    scope, qs = _scope(request, Query.objects.select_related("owner", "approved_by"), "owner")
    status = request.GET.get("status", "")
    heavy = Q(health_level__in=HEAVY_LEVELS)
    if status == "needs":
        qs = qs.filter(heavy).exclude(status=Query.APPROVED)
    elif status == "free":
        qs = qs.exclude(heavy).exclude(health_level="")
    elif status in (Query.PENDING, Query.APPROVED, Query.REJECTED):
        qs = qs.filter(heavy, status=status)
    search = request.GET.get("q", "").strip()
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(sql__icontains=search))
    page = Paginator(qs.annotate(n_boards=Count("widgets__dashboard", distinct=True)).prefetch_related("tags")
                     .order_by("-updated").distinct(), 50).get_page(request.GET.get("page"))
    return render(request, "dash/queries.html", {
        "page": page, "scope": scope, "scopes": SCOPES, "search": search, "status": status,
        "status_opts": APPROVAL_FILTERS, "tag": request.GET.get("tag", ""),
        "favs": set(request.user.favorite_queries.values_list("pk", flat=True)),
        "all_tags": Tag.objects.filter(queries__archived_at__isnull=True).distinct()[:40],
    })


@login_required
def history(request):
    if not _is_analyst(request.user):
        return HttpResponseForbidden("History shows everyone's SQL, so it needs Analyst rights.")
    scope, qs = _scope(request, QueryRun.objects.select_related("user", "query"), "user")
    status = request.GET.get("status", "")
    if status in ("ok", "error"):
        qs = qs.filter(ok=(status == "ok"))
    search = request.GET.get("q", "").strip()
    if search:
        qs = qs.filter(sql__icontains=search)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "dash/history.html", {
        "page": page, "scope": scope, "scopes": SCOPES, "status": status, "search": search,
        "status_opts": [("", "Any"), ("ok", "Succeeded"), ("error", "Failed")],
    })


@login_required
def download_history(request):
    if not _is_analyst(request.user):
        return HttpResponseForbidden("Download history shows everyone's SQL, so it needs Analyst rights.")
    scope, qs = _scope(request, DownloadLog.objects.select_related("user", "query"), "user")
    status = request.GET.get("status", "")
    if status in ("ok", "error"):
        qs = qs.filter(ok=(status == "ok"))
    search = request.GET.get("q", "").strip()
    if search:
        qs = qs.filter(Q(sql__icontains=search) | Q(query__name__icontains=search))
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "dash/downloads.html", {
        "page": page, "scope": scope, "scopes": SCOPES, "status": status, "search": search,
        "status_opts": [("", "Any"), ("ok", "Succeeded"), ("error", "Failed")],
    })


def can_change(user, query):
    """Owners and staff can change a query; everyone else can view, run and copy it."""
    return user.is_staff or query.owner_id == user.id


def _local_next(url):
    """Only same-site paths ("/query/5/"), never another site."""
    from django.utils.http import url_has_allowed_host_and_scheme
    return url if url and url.startswith("/") and url_has_allowed_host_and_scheme(url, allowed_hosts=None) else ""


def _is_analyst(user):
    return user.has_perm("dash.run_adhoc")


@login_required
def edit(request, pk=None):
    obj = get_object_or_404(Query, pk=pk) if pk else None
    analyst = _is_analyst(request.user)
    if obj is None and not analyst:
        return HttpResponseForbidden("You need Analyst rights to write queries.")
    if request.method == "POST" and not analyst:
        return HttpResponseForbidden("You need Analyst rights to save queries.")
    editable = obj is None or (can_change(request.user, obj) and not obj.archived_at)
    old_fp = obj.fingerprint if obj else ""
    src_key, db = split_location(request.GET.get("db", ""))       # "Open in editor" from History
    initial = {} if obj else {"sql": request.GET.get("sql", ""), "database": db,
                              "data_source": int(src_key[1:]) if src_key[1:].isdigit() else None}
    # Someone else's query: the form saves a new copy owned by the current user.
    form = QueryForm(request.POST or None, instance=obj if editable else None,
                     initial=initial if editable else QueryForm(instance=obj).initial)
    if request.method == "POST" and form.is_valid():
        if editable and obj:
            with transaction.atomic():
                # Lock the row and write only what the form edits: approval fields change only through
                # the approval workflow, so a decision made meanwhile is never overwritten.
                q = Query.objects.select_for_update().get(pk=obj.pk)
                old_fp = q.fingerprint
                for field in QueryForm.Meta.fields:
                    setattr(q, field, form.cleaned_data[field])
                q.save(update_fields=QueryForm.Meta.fields + ["updated"])
                approvals.on_saved(q, old_fp, request.user)
                versions.record(q, request.user)
                q.tags.set(Tag.for_text(request.POST.get("tags", "")))
        else:
            q = form.save(commit=False)
            q.pk = None
            q.owner = request.user
            q.status, q.approved_hash, q.approved_by, q.approved_at = Query.DRAFT, "", None, None
            q.save()
            approvals.on_created(q, request.user)
            versions.record(q, request.user, note="" if obj is None else f"copy of #{obj.pk} ({obj.name})"[:200])
            q.tags.set(Tag.for_text(request.POST.get("tags", "")))
        bound = params.bind_defaults(q)
        health = analyzer.analyze(q.sql, q.location or None, bound=bound)
        if bound is not None or not q.params:
            approvals.record_health(q, health)
        if q.blocked:
            messages.warning(request, f"Saved “{q.name}”. It is a heavy query ({health['label']}): "
                                      "request approval below before anyone can run it.")
        else:
            messages.success(request, f"Saved “{q.name}”.")
        return redirect("edit", q.pk)
    return render(request, "dash/edit.html", {
        "form": form, "obj": obj, "editable": editable and analyst, "analyst": analyst,
        "readonly": not analyst,
        "can_request": bool(obj and obj.owner_id == request.user.id and obj.blocked
                            and obj.status in (Query.DRAFT, Query.REJECTED)),
        "can_review": bool(obj and obj.heavy and approvals.can_approve(request.user, obj)),
        "reviews": obj.reviews.select_related("actor")[:5] if obj else [],
        "ai_enabled": ai.enabled() and request.user.has_perm("dash.use_ai"),
        "on_boards": dashboards.visible(request.user).filter(widgets__query=obj).distinct() if obj else [],
        "my_boards": dashboards.editable(request.user) if obj and analyst else [],
        "can_add": bool(obj and analyst and approvals.can_run_saved(request.user, obj)),
        "widths": Widget.WIDTHS,
        "sources": datasources.options(),
        "tags_text": ", ".join(obj.tags.values_list("name", flat=True)) if obj else "",
        "can_archive": bool(obj and analyst and can_change(request.user, obj)),
        "schedules": Query.SCHEDULES,
        "weekdays": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "is_fav": bool(obj and obj.favorited_by.filter(pk=request.user.pk).exists()),
        "version": versions.latest(obj) if obj else None,
        "snippets_on": analyst,
        "param_types": params.TYPES, "range_tokens": params.RANGE_TOKENS, "date_tokens": params.DATE_TOKENS,
    })


@login_required
@require_POST
def request_approval(request, pk):
    q = get_object_or_404(Query, pk=pk)
    try:
        approvals.request_approval(q, request.user)
        messages.success(request, "Approval requested. An approver will review it.")
        if ai.enabled() and request.user.has_perm("dash.use_ai"):
            # Give the approver an AI review of exactly this request; failures never block it.
            try:
                result = ai.review(q.sql, q.database, request.user)
                QueryReview.objects.filter(pk=q.reviews.filter(action="requested").first().pk) \
                    .update(analysis_id=result["id"])
            except (ai.AIError, runner.QueryError):
                pass
    except approvals.ApprovalError as e:
        messages.error(request, str(e))
    return redirect("edit", pk)


@login_required
@require_POST
def decide(request, pk):
    q = get_object_or_404(Query, pk=pk)
    try:
        approvals.decide(q, request.user, request.POST.get("action", ""), request.POST.get("note", ""),
                         seen_hash=request.POST.get("sql_hash", ""))
        q.refresh_from_db()
        messages.success(request, f"“{q.name}” is now {q.get_status_display().lower()}.")
    except approvals.ApprovalError as e:
        messages.error(request, str(e))
    return redirect(_local_next(request.POST.get("next")) or "approvals")


@login_required
def approvals_page(request):
    if not request.user.has_perm("dash.approve_query"):
        return HttpResponseForbidden("Approvers only.")
    pending = []
    for q in Query.objects.filter(status=Query.PENDING).select_related("owner").order_by("updated"):
        # built-in check is cached; AI review was stored when approval was requested
        bound = params.bind_defaults(q)
        q.health = analyzer.public(analyzer.analyze(q.sql, q.location or None, bound=bound))
        if q.health.get("transient"):
            q.health_level = q.health_level or "unestimated"   # keep listing it; can't check right now
        elif q.health["level"] != "unknown":
            q.health_level = q.health["level"]                  # for this page only: no write on GET
        unknown = bool(q.params) and bound is None       # parameters without defaults: approver decides
        if not q.heavy and not unknown:
            continue                       # light queries need no approval (left over from the old rule)
        pending.append(q)
        req = q.reviews.filter(action="requested").select_related("analysis").first()
        q.ai = req.analysis.result if req and req.analysis and req.sql_hash == q.fingerprint else None
    recent = QueryReview.objects.filter(action__in=["approved", "rejected", "revoked"]) \
        .select_related("query", "actor")[:20]
    return render(request, "dash/approvals.html", {"pending": pending, "recent": recent})


@login_required
@require_POST
def delete(request, pk):
    q = get_object_or_404(Query, pk=pk)
    if not can_change(request.user, q):
        return HttpResponseForbidden("Only the owner or an admin can delete this query.")
    from . import feature_views as fv
    return fv.archive_query(request, pk)               # nothing is deleted: archive instead


@login_required
@require_POST
def run_adhoc(request):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights to run SQL in the editor."}, status=403)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "Send a JSON object."}, status=400)
    sql, db = body.get("sql", ""), body.get("database") or ""
    try:
        loc = _where(body.get("source"), db)
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)
    query_id = _int(body.get("query_id"))
    saved = Query.objects.filter(pk=query_id).first() if query_id else None
    same = bool(saved and saved.fingerprint == fingerprint(loc, sql))
    bound, problem = _bind(sql, body.get("param_specs") if body.get("param_specs") is not None
                           else (saved.params if saved else []), body.get("params"))
    if problem:
        return problem
    # Health gate: EXPLAIN first (cheap, cached). Heavy queries need approval (approvers: a confirm).
    limit = body.get("limit") is True
    verdict, health = approvals.gate(request.user, sql, loc, confirm=body.get("confirm_risk") is True,
                                     limit=limit, bound=bound)
    if verdict == approvals.UNAVAILABLE:
        return _unavailable(health)
    if same and not limit and not bound[2]:     # a 'Limit N' or parameter run says little about the default cost
        approvals.record_health(saved, health)
    health = analyzer.public(health)
    if verdict == approvals.NEEDS_CONFIRM:
        return JsonResponse({"needs_confirm": True, "health": health,
                             "error": "Not run: this is a heavy query. Review the warnings, then confirm."}, status=409)
    if verdict == approvals.NEEDS_APPROVAL:
        return JsonResponse({"needs_approval": True, "health": health,
                             "saved": same, "status": saved.status if same else "",
                             "can_request": same and saved.owner_id == request.user.id
                                            and saved.status in (Query.DRAFT, Query.REJECTED),
                             "error": "Not run: heavy queries need an approver's OK before they run."}, status=409)
    run = QueryRun(user=request.user, query=saved, database=loc, sql=sql, sql_hash=fingerprint(loc, sql),
                   override=verdict == approvals.OVERRIDE, params=bound[2], source="editor")
    run_id = str(body.get("run_id") or "")[:64] or None
    release = _run_slot(request.user)
    if release is None:
        return JsonResponse({"error": BUSY}, status=429)
    start = time.monotonic()
    try:
        data = runner.run(bound[0], loc or None, limit=limit, args=bound[1], run_id=run_id, user_id=request.user.pk)
        run.rows = data["row_count"]
        data.pop("bytes", None)
        resp = JsonResponse({**data, "health": health, "params": bound[2]})
    except runner.ResultTooLarge as e:
        run.ok, run.error = False, str(e)
        resp = _too_large(e, health)
    except runner.QueryError as e:
        run.ok, run.error = False, str(e)
        resp = JsonResponse({"error": str(e), "health": health, "code": e.code if isinstance(e.code, str) else None},
                            status=400)
    finally:
        release()
    run.duration_ms = int((time.monotonic() - start) * 1000)
    run.save()
    return resp


@login_required
@require_POST
def cancel_run(request):
    """Stop button in the editor: kills the person's own running query on MySQL."""
    body = _json_body(request) or {}
    ok = runner.cancel(str(body.get("run_id") or "")[:64], request.user)
    return JsonResponse({"ok": ok, "error": "" if ok else "That query has already finished."},
                        status=200 if ok else 404)


@login_required
def run_saved(request, pk):
    """Dashboard cards / read-only page: cached per query version and parameter values, so page loads
    don't hit MySQL every time. Parameter values: ?p={"name": value, ...} (else the defaults)."""
    q = get_object_or_404(Query, pk=pk)
    if q.archived_at:
        return JsonResponse({"error": "This query is archived. Restore it to run it again.", "code": "archived"},
                            status=410)
    bound, problem = _bind(q.sql, q.params, _saved_values(request))
    if problem:
        return problem
    values = hashlib.sha1(json.dumps(bound[2], sort_keys=True).encode()).hexdigest()[:10] if bound[2] else "-"
    # The approval state is part of the key: a revoke (or new approval) never reuses an old result.
    key = f"sd:result:{q.pk}:{q.fingerprint}:{q.status}:{(q.approved_hash or '-')[:12]}:{values}"
    # A manual refresh re-runs the query, but at most once per 15 s per query (many viewers clicking = one run)
    forced = request.GET.get("refresh") == "1" and cache.add(f"sd:refresh-lock:{q.pk}:{values}", 1, 15)
    if not forced and (data := cache.get(key)) is not None:
        return JsonResponse(data)          # already ran (it passed the approval gate when it did)
    if not forced and not q.blocked:       # scheduled: show the stored result, run nothing on view
        from . import scheduler
        max_age = scheduler.freshness(q)
        if max_age and (data := scheduler.stored(q, bound[2], max_age)) is not None:
            return JsonResponse(data)
    verdict, health = approvals.gate(request.user, q.sql, q.location, allow_override=False, bound=bound)
    if verdict == approvals.UNAVAILABLE:
        return _unavailable(health)
    if not bound[2]:
        approvals.record_health(q, health)
    if verdict != approvals.OK:
        return JsonResponse({"needs_approval": True, "code": "needs_approval", "health": analyzer.public(health),
                             "error": f"Heavy query ({health['label']}): it runs once an approver approves it."},
                            status=409)
    # Single flight: when many viewers open the dashboard at once, one request runs the query and
    # the others wait for its result instead of sending the same SQL to MySQL N times.
    lock = f"sd:run-lock:{key}"
    if not cache.add(lock, 1, settings.QUERY_TIMEOUT_MS // 1000 + 15):
        deadline = time.monotonic() + settings.QUERY_TIMEOUT_MS / 1000 + 5
        while time.monotonic() < deadline and cache.get(lock) is not None:
            time.sleep(0.3)
            if (data := cache.get(key)) is not None:
                return JsonResponse(data)
    release = _run_slot(request.user)
    if release is None:
        cache.delete(lock)
        return JsonResponse({"error": BUSY}, status=429)
    try:
        data = runner.run(bound[0], q.location or None, args=bound[1])
    except runner.ResultTooLarge as e:
        return _too_large(e, None)
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)
    finally:
        release()
        cache.delete(lock)
    data["fetched_at"] = timezone.now().isoformat()
    data["params"] = bound[2]
    if data.pop("bytes", 0) <= settings.RESULT_CACHE_MAX_MB * 1024 * 1024:   # don't bloat the cache
        cache.set(key, data, settings.RESULT_CACHE_SECONDS)
    return JsonResponse(data)


@login_required
@require_POST
def analyze(request):
    """Built-in health check without running the query."""
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "Send a JSON object."}, status=400)
    sql = body.get("sql", "")
    try:
        loc = _where(body.get("source"), body.get("database"))
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)
    bound, problem = _bind(sql, body.get("param_specs") or [], body.get("params"))
    if problem:
        return problem
    return JsonResponse(analyzer.public(analyzer.analyze(sql, loc or None, limit=body.get("limit") is True,
                                                         bound=bound)))


@login_required
@require_POST
def analyze_ai(request):
    """Claude review of the query (on click). Never runs the query."""
    if not request.user.has_perm("dash.use_ai"):
        return JsonResponse({"error": "You don't have AI access."}, status=403)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "Send a JSON object."}, status=400)
    sql = body.get("sql", "")
    try:
        loc = _where(body.get("source"), body.get("database"))
        bound, problem = _bind(sql, body.get("param_specs") or [], body.get("params"))
        if problem:
            return problem
        return JsonResponse(ai.review(sql, loc or None, request.user, force=body.get("force") is True, bound=bound))
    except ai.AIError as e:
        return JsonResponse({"error": str(e)}, status=e.status)
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)


# ---------------------------------------------------------------- downloads
def _download_slot(user):
    """At most DOWNLOAD_CONCURRENCY downloads at once per user. -> release() or None when full."""
    return _slot(f"sd:dl-active:{user.pk}", settings.DOWNLOAD_CONCURRENCY, 900)


def _run_slot(user):
    """At most RUN_CONCURRENCY queries running at once per person (dashboards load 4 at a time), so
    one person can't tie up every web thread and the production MySQL. -> release() or None."""
    return _slot(f"sd:run-active:{user.pk}", settings.RUN_CONCURRENCY, settings.QUERY_TIMEOUT_MS // 1000 + 60)


BUSY = "You have too many queries running at once. Wait for one to finish, then try again."


def _slot(key, limit, ttl):
    cache.add(key, 0, ttl)                       # expires on its own if a worker dies mid-run
    try:
        active = cache.incr(key)
    except ValueError:
        cache.set(key, 1, ttl)
        active = 1
    if active > limit:
        cache.decr(key)
        return None

    def release():
        try:
            cache.decr(key)
        except ValueError:
            pass
    return release


def _download_rate_ok(user):
    """DOWNLOAD_RATE_PER_HOUR per user. The log gives the last hour; an atomic counter stops several
    simultaneous requests from all slipping under the limit at once."""
    rate = settings.DOWNLOAD_RATE_PER_HOUR
    if DownloadLog.objects.filter(user=user, created__gte=timezone.now() - timedelta(hours=1)).count() >= rate:
        return False
    key = f"sd:dl-rate:{user.pk}:{int(time.time() // 3600)}"
    cache.add(key, 0, 3700)
    try:
        started = cache.incr(key)
    except ValueError:
        cache.set(key, 1, 3700)
        started = 1
    return started <= rate


def _download(request, sql, database, fmt, limit=False, query=None, name="query", bound=None):
    """Build the full result into a temp file, then send it with an exact Content-Length, so a
    download arrives complete or fails visibly. Every attempt is logged."""
    if fmt not in export.FORMATS or (fmt == "xlsx" and not export.xlsx_available()):
        return JsonResponse({"error": "Pick CSV, Excel, JSON, HTML or TSV."}, status=400)
    if not _download_rate_ok(request.user):
        return JsonResponse({"error": f"Download limit reached ({settings.DOWNLOAD_RATE_PER_HOUR} per hour). "
                                      "Try again later."}, status=429)
    release = _download_slot(request.user)
    if release is None:
        return JsonResponse({"error": f"You already have {settings.DOWNLOAD_CONCURRENCY} downloads running. "
                                      "Wait for one to finish."}, status=429)
    log = DownloadLog(user=request.user, query=query, database=database or "", sql=sql,
                      sql_hash=fingerprint(database or None, sql), fmt=fmt)
    run_sql, args = (bound[0], bound[1]) if bound and bound[1] is not None else (sql, None)
    start = time.monotonic()
    if settings.DOWNLOAD_TMP_DIR:            # on disk: a big file mustn't fill a RAM-backed /tmp
        os.makedirs(settings.DOWNLOAD_TMP_DIR, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(prefix="simpledash-", suffix="." + export.FORMATS[fmt][1],
                                      dir=settings.DOWNLOAD_TMP_DIR)
    try:
        counter = export.write(fmt, runner.stream(run_sql, database or None, limit=limit, clean=False, args=args),
                               tmp, title=name)
        log.rows, log.bytes, log.ok = counter.rows, counter.bytes, True
    except (runner.QueryError, export.ExportError) as e:
        tmp.close()                               # deletes the partial file
        log.error = str(e)
        return JsonResponse({"error": str(e)}, status=400)
    except Exception as e:                        # never leave the slot taken or the attempt unlogged
        tmp.close()
        log.error = f"Unexpected error: {e.__class__.__name__}"
        raise
    finally:
        log.duration_ms = int((time.monotonic() - start) * 1000)
        log.save()
        release()
    tmp.seek(0)
    content_type, ext, _ = export.FORMATS[fmt]
    resp = FileResponse(tmp, as_attachment=True, filename=export.filename(name, ext), content_type=content_type)
    resp["X-Row-Count"] = str(log.rows)
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
@require_POST
def download_adhoc(request):
    """Editor download: the SQL that was last run, all rows (or the 'Limit N' rows)."""
    if not _is_analyst(request.user) or not request.user.has_perm("dash.download_data"):
        return JsonResponse({"error": "You don't have permission to download data."}, status=403)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "Send a JSON object."}, status=400)
    sql, limit = body.get("sql", ""), body.get("limit") is True
    try:
        loc = _where(body.get("source"), body.get("database"))
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)
    query_id = _int(body.get("query_id"))
    query = Query.objects.filter(pk=query_id).first() if query_id else None
    bound, problem = _bind(sql, body.get("param_specs") if body.get("param_specs") is not None
                           else (query.params if query else []), body.get("params"))
    if problem:
        return problem
    # Gate exactly what the download runs: no browser cap, so no 'LIMIT 100001' in the plan either.
    verdict, health = approvals.gate(request.user, sql, loc, confirm=body.get("confirm_risk") is True, limit=limit,
                                     guard=False, bound=bound)
    if verdict == approvals.UNAVAILABLE:
        return _unavailable(health)
    if verdict in (approvals.NEEDS_APPROVAL, approvals.NEEDS_CONFIRM):
        return JsonResponse({"error": "Heavy query: it needs approval before it can run or be downloaded.",
                             verdict: True, "health": analyzer.public(health)}, status=409)
    name = query.name if query and query.fingerprint == fingerprint(loc, sql) else "query"
    return _download(request, sql, loc, body.get("fmt", ""), limit=limit, query=query, name=name, bound=bound)


@login_required
@require_POST
def download_saved(request, pk):
    """Saved query / dashboard widget download: always the full, fresh result."""
    q = get_object_or_404(Query, pk=pk)
    if not request.user.has_perm("dash.download_data"):
        return JsonResponse({"error": "You don't have permission to download data."}, status=403)
    if q.archived_at:
        return JsonResponse({"error": "This query is archived. Restore it to download it.", "code": "archived"},
                            status=410)
    body = _json_body(request) or {}
    bound, problem = _bind(q.sql, q.params, body.get("params") if isinstance(body.get("params"), dict) else {})
    if problem:
        return problem
    verdict, health = approvals.gate(request.user, q.sql, q.location, allow_override=False, guard=False, bound=bound)
    if verdict == approvals.UNAVAILABLE:
        return _unavailable(health)
    if verdict != approvals.OK:
        return JsonResponse({"error": f"Heavy query ({health['label']}): it can be downloaded once an approver "
                                      "approves it.", "needs_approval": True}, status=409)
    return _download(request, q.sql, q.location, body.get("fmt", ""), query=q, name=q.name, bound=bound)
