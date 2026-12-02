import json
import time

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.utils import timezone
from django.core.paginator import Paginator
from django.db.models import Q
from django.contrib import messages
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import ai, analyzer, approvals, runner
from .models import Query, QueryAnalysis, QueryReview, QueryRun, fingerprint

SCOPES = [("all", "All"), ("mine", "My"), ("others", "Others")]


class QueryForm(forms.ModelForm):
    class Meta:
        model = Query
        fields = ["name", "database", "sql", "chart", "x_col", "y_col", "on_dashboard", "position"]
        widgets = {
            "sql": forms.Textarea(attrs={"rows": 10, "spellcheck": "false"}),
            "database": forms.HiddenInput(),
        }

    def clean_sql(self):
        try:
            runner.check_sql(self.cleaned_data["sql"])
        except runner.QueryError as e:
            raise forms.ValidationError(str(e))
        return self.cleaned_data["sql"]


def _result(fn, *args):
    try:
        return JsonResponse(fn(*args), safe=False)
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)


def _scope(request, qs, user_field):
    """Filter a queryset by ?scope=all|mine|others relative to the current user."""
    scope = request.GET.get("scope", "all")
    if scope == "mine":
        qs = qs.filter(**{user_field: request.user})
    elif scope == "others":
        qs = qs.exclude(**{user_field: request.user})
    return scope, qs


@login_required
def databases(request):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    return _result(runner.list_databases, request.GET.get("refresh") == "1")


@login_required
def schema(request, db):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    refresh = request.GET.get("refresh") == "1"
    if db not in runner.list_databases(refresh):
        return JsonResponse({"error": "Unknown database"}, status=404)
    return _result(runner.schema, db, refresh)


@login_required
def dashboard(request):
    qs = Query.objects.filter(on_dashboard=True, status=Query.APPROVED).select_related("approved_by")
    return render(request, "dash/dashboard.html", {"queries": [q for q in qs if q.is_approved]})


@login_required
def query_list(request):
    scope, qs = _scope(request, Query.objects.select_related("owner", "approved_by"), "owner")
    if not _is_analyst(request.user):
        qs = qs.filter(status=Query.APPROVED)          # viewers only see approved work
    status = request.GET.get("status", "")
    if status in dict(Query.STATUSES):
        qs = qs.filter(status=status)
    search = request.GET.get("q", "").strip()
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(sql__icontains=search))
    page = Paginator(qs.order_by("-updated"), 50).get_page(request.GET.get("page"))
    return render(request, "dash/queries.html", {
        "page": page, "scope": scope, "scopes": SCOPES, "search": search, "status": status,
        "status_opts": [("", "Any")] + Query.STATUSES,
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


def can_change(user, query):
    """Owners and staff can change a query; everyone else can view, run and copy it."""
    return user.is_staff or query.owner_id == user.id


def _is_analyst(user):
    return user.has_perm("dash.run_adhoc")


@login_required
def edit(request, pk=None):
    obj = get_object_or_404(Query, pk=pk) if pk else None
    analyst = _is_analyst(request.user)
    if obj is None and not analyst:
        return HttpResponseForbidden("You need Analyst rights to write queries.")
    if obj is not None and not approvals.can_run_saved(request.user, obj) and not can_change(request.user, obj):
        return HttpResponseForbidden("This query isn't approved yet.")
    if request.method == "POST" and not analyst:
        return HttpResponseForbidden("You need Analyst rights to save queries.")
    editable = obj is None or can_change(request.user, obj)
    old_fp = obj.fingerprint if obj else ""
    initial = {} if obj else {"sql": request.GET.get("sql", ""), "database": request.GET.get("db", "")}
    # Someone else's query: the form saves a new copy owned by the current user.
    form = QueryForm(request.POST or None, instance=obj if editable else None,
                     initial=initial if editable else QueryForm(instance=obj).initial)
    if request.method == "POST" and form.is_valid():
        q = form.save(commit=False)
        if not editable:
            q.pk = None
        if not q.owner_id or not editable:
            q.owner = request.user
        q.save()
        if editable and obj:
            approvals.on_saved(q, old_fp, request.user)
        else:
            approvals.on_created(q, request.user)
        if q.status != Query.APPROVED:
            messages.info(request, f"Saved “{q.name}”. It appears on the dashboard once it's approved.")
            return redirect("edit", q.pk)
        return redirect("dashboard")
    return render(request, "dash/edit.html", {
        "form": form, "obj": obj, "editable": editable and analyst, "analyst": analyst,
        "readonly": not analyst,
        "can_request": bool(obj and obj.owner_id == request.user.id and obj.status in (Query.DRAFT, Query.REJECTED)),
        "can_review": bool(obj and approvals.can_approve(request.user, obj)),
        "reviews": obj.reviews.select_related("actor")[:5] if obj else [],
        "ai_enabled": ai.enabled() and request.user.has_perm("dash.use_ai"),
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
    return redirect(request.POST.get("next") or "approvals")


@login_required
def approvals_page(request):
    if not request.user.has_perm("dash.approve_query"):
        return HttpResponseForbidden("Approvers only.")
    pending = list(Query.objects.filter(status=Query.PENDING).select_related("owner").order_by("updated"))
    for q in pending:   # built-in check is cached; AI review was stored when approval was requested
        q.health = analyzer.public(analyzer.analyze(q.sql, q.database or None))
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
    q.delete()
    return redirect("dashboard")


@login_required
@require_POST
def run_adhoc(request):
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights to run SQL in the editor."}, status=403)
    body = json.loads(request.body or "{}")
    sql, db = body.get("sql", ""), body.get("database") or ""
    query_id = body.get("query_id") if Query.objects.filter(pk=body.get("query_id") or 0).exists() else None
    # Health gate: EXPLAIN first (cheap, cached). A query that would choke the DB needs explicit confirmation.
    health = analyzer.public(analyzer.analyze(sql, db or None))
    if health["level"] == "choke" and body.get("confirm_risk") is not True:
        return JsonResponse({"needs_confirm": True, "health": health,
                             "error": "Not run: this query looks too heavy. Review the warnings, then confirm."}, status=409)
    run = QueryRun(user=request.user, query_id=query_id, database=db, sql=sql, sql_hash=fingerprint(db, sql))
    start = time.monotonic()
    try:
        data = runner.run(sql, db or None)
        run.rows = len(data["rows"])
        resp = JsonResponse({**data, "health": health})
    except runner.QueryError as e:
        run.ok, run.error = False, str(e)
        resp = JsonResponse({"error": str(e), "health": health}, status=400)
    run.duration_ms = int((time.monotonic() - start) * 1000)
    run.save()
    return resp


@login_required
def run_saved(request, pk):
    """Dashboard cards: cached per query version, so page loads don't hit MySQL every time."""
    q = get_object_or_404(Query, pk=pk)
    if not approvals.can_run_saved(request.user, q):
        return JsonResponse({"error": "This query isn't approved yet."}, status=403)
    key = f"sd:result:{q.pk}:{q.fingerprint}"
    data = None if request.GET.get("refresh") == "1" else cache.get(key)
    if data is None:
        try:
            data = runner.run(q.sql, q.database or None)
        except runner.QueryError as e:
            return JsonResponse({"error": str(e)}, status=400)
        data["fetched_at"] = timezone.now().isoformat()
        cache.set(key, data, settings.RESULT_CACHE_SECONDS)
    return JsonResponse(data)


@login_required
@require_POST
def analyze(request):
    """Built-in health check without running the query."""
    if not _is_analyst(request.user):
        return JsonResponse({"error": "You need Analyst rights."}, status=403)
    body = json.loads(request.body or "{}")
    return JsonResponse(analyzer.public(analyzer.analyze(body.get("sql", ""), body.get("database") or None)))


@login_required
@require_POST
def analyze_ai(request):
    """Claude review of the query (on click). Never runs the query."""
    if not request.user.has_perm("dash.use_ai"):
        return JsonResponse({"error": "You don't have AI access."}, status=403)
    body = json.loads(request.body or "{}")
    try:
        return JsonResponse(ai.review(body.get("sql", ""), body.get("database") or None, request.user,
                                      force=body.get("force") is True))
    except ai.AIError as e:
        return JsonResponse({"error": str(e)}, status=e.status)
    except runner.QueryError as e:
        return JsonResponse({"error": str(e)}, status=400)
