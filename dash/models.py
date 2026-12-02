from django.conf import settings
from django.db import models


class Query(models.Model):
    CHARTS = [("table", "Table"), ("bar", "Bar"), ("line", "Line"), ("pie", "Pie"), ("number", "Number")]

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

    class Meta:
        ordering = ["position", "id"]
        verbose_name_plural = "queries"

    def __str__(self):
        return self.name


class QueryRun(models.Model):
    """One execution from the editor: who ran what, where, and how it went."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    query = models.ForeignKey(Query, null=True, blank=True, on_delete=models.SET_NULL)
    database = models.CharField(max_length=64, blank=True)
    sql = models.TextField()
    ok = models.BooleanField(default=True)
    rows = models.PositiveIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]
