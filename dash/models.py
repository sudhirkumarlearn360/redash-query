import hashlib

from django.conf import settings
from django.db import models


def fingerprint(database, sql):
    """Identity of 'this SQL on this database'. Approval is tied to it."""
    return hashlib.sha256(f"{database or ''}\n{(sql or '').strip()}".encode()).hexdigest()


class Query(models.Model):
    CHARTS = [("table", "Table"), ("bar", "Bar"), ("line", "Line"), ("pie", "Pie"), ("number", "Number")]
    DRAFT, PENDING, APPROVED, REJECTED = "draft", "pending", "approved", "rejected"
    STATUSES = [(DRAFT, "Draft"), (PENDING, "Pending approval"), (APPROVED, "Approved"), (REJECTED, "Rejected")]

    name = models.CharField(max_length=200)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    database = models.CharField(max_length=64, blank=True)
    sql = models.TextField()
    chart = models.CharField(max_length=10, choices=CHARTS, default="table")
    x_col = models.CharField("X / label column", max_length=100, blank=True)
    y_col = models.CharField("Y / value column", max_length=100, blank=True)
    on_dashboard = models.BooleanField(default=True)
    position = models.PositiveIntegerField(default=0)
    updated = models.DateTimeField(auto_now=True)

    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT, db_index=True)
    approved_hash = models.CharField(max_length=64, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="approved_queries")
    approved_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    class Meta:
        ordering = ["position", "id"]
        verbose_name_plural = "queries"
        permissions = [
            ("run_adhoc", "Can run SQL in the editor"),
            ("approve_query", "Can approve queries"),
            ("use_ai", "Can use AI analysis"),
        ]

    def __str__(self):
        return self.name

    @property
    def fingerprint(self):
        return fingerprint(self.database, self.sql)

    @property
    def is_approved(self):
        """Approved AND the SQL/database are exactly what was approved."""
        return self.status == self.APPROVED and self.approved_hash == self.fingerprint


class QueryReview(models.Model):
    """Audit trail of every approval action."""

    ACTIONS = [(a, a) for a in ("edited", "requested", "approved", "rejected", "revoked", "reset", "grandfathered")]

    query = models.ForeignKey(Query, on_delete=models.CASCADE, related_name="reviews")
    action = models.CharField(max_length=15, choices=ACTIONS)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    note = models.TextField(blank=True)
    sql_hash = models.CharField(max_length=64, blank=True)
    analysis = models.ForeignKey("QueryAnalysis", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="AI review produced when approval was requested")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]


class QueryAnalysis(models.Model):
    """Cached health check (built-in or AI) for one SQL fingerprint."""

    sql_hash = models.CharField(max_length=64, db_index=True)
    database = models.CharField(max_length=64, blank=True)
    source = models.CharField(max_length=10, choices=[("builtin", "Built-in"), ("ai", "AI")])
    model = models.CharField(max_length=60, blank=True)
    result = models.JSONField(default=dict)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]


class QueryRun(models.Model):
    """One execution from the editor: who ran what, where, and how it went."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    query = models.ForeignKey(Query, null=True, blank=True, on_delete=models.SET_NULL)
    database = models.CharField(max_length=64, blank=True)
    sql = models.TextField()
    sql_hash = models.CharField(max_length=64, blank=True, db_index=True)
    ok = models.BooleanField(default=True)
    rows = models.PositiveIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]
