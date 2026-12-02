import json
import time

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.utils import timezone
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import runner
from .models import Query, QueryRun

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
    return _result(runner.list_databases)


@login_required
def schema(request, db):
    refresh = request.GET.get("refresh") == "1"
    if db not in runner.list_databases(refresh):
        return JsonResponse({"error": "Unknown database"}, status=404)
    return _result(runner.schema, db, refresh)


@login_required
def dashboard(request):
    return render(request, "dash/dashboard.html", {"queries": Query.objects.filter(on_dashboard=True)})


@login_required
def query_list(request):
    scope, qs = _scope(request, Query.objects.select_related("owner"), "owner")
    search = request.GET.get("q", "").strip()
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(sql__icontains=search))
    page = Paginator(qs.order_by("-updated"), 50).get_page(request.GET.get("page"))
    return render(request, "dash/queries.html", {"page": page, "scope": scope, "scopes": SCOPES, "search": search})


@login_required
def history(request):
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


@login_required
def edit(request, pk=None):
    obj = get_object_or_404(Query, pk=pk) if pk else None
    editable = obj is None or can_change(request.user, obj)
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
        return redirect("dashboard")
    return render(request, "dash/edit.html", {"form": form, "obj": obj, "editable": editable})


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
    body = json.loads(request.body or "{}")
    sql, db = body.get("sql", ""), body.get("database") or ""
    query_id = body.get("query_id") if Query.objects.filter(pk=body.get("query_id") or 0).exists() else None
    run = QueryRun(user=request.user, query_id=query_id, database=db, sql=sql)
    start = time.monotonic()
    try:
        data = runner.run(sql, db or None)
        run.rows = len(data["rows"])
        resp = JsonResponse(data)
    except runner.QueryError as e:
        run.ok, run.error = False, str(e)
        resp = JsonResponse({"error": str(e)}, status=400)
    run.duration_ms = int((time.monotonic() - start) * 1000)
    run.save()
    return resp


@login_required
def run_saved(request, pk):
    """Dashboard cards: cached per query version, so page loads don't hit MySQL every time."""
    q = get_object_or_404(Query, pk=pk)
    key = f"sd:result:{q.pk}:{q.updated.timestamp()}"
    data = None if request.GET.get("refresh") == "1" else cache.get(key)
    if data is None:
        try:
            data = runner.run(q.sql, q.database or None)
        except runner.QueryError as e:
            return JsonResponse({"error": str(e)}, status=400)
        data["fetched_at"] = timezone.now().isoformat()
        cache.set(key, data, settings.RESULT_CACHE_SECONDS)
    return JsonResponse(data)
