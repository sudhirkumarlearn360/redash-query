import hashlib
import re

from django.conf import settings
from django.db import models

LEVELS = ["fast", "moderate", "slow", "choke"]
UNESTIMATED = "unestimated"      # EXPLAIN itself took too long: treated as heavy


def normalize_sql(sql):
    """Ignore surrounding whitespace and trailing semicolons: 'SELECT 1;' is 'SELECT 1'."""
    return re.sub(r"[\s;]+$", "", (sql or "").strip())


LOCATION_SEP = "::"


def location(source_key, database):
    """Where a query runs: "<db>" on the Default source, "<source key>::<db>" elsewhere."""
    database = database or ""
    return f"{source_key}{LOCATION_SEP}{database}" if source_key else database


def split_location(loc):
    """ "s3::sales" -> ("s3", "sales");  "sales" -> ("", "sales")."""
    loc = loc or ""
    if LOCATION_SEP in loc:
        key, _, db = loc.partition(LOCATION_SEP)
        return key, db
    return "", loc


def fingerprint(database, sql):
    """Identity of 'this SQL on this database'. Approval is tied to it."""
    return hashlib.sha256(f"{database or ''}\n{normalize_sql(sql)}".encode()).hexdigest()


def is_heavy(level):
    """Heavy queries need approval before they run (APPROVAL_LEVEL: slow or choke)."""
    if level == UNESTIMATED:
        return True
    if level not in LEVELS:
        return False
    return LEVELS.index(level) >= LEVELS.index(getattr(settings, "APPROVAL_LEVEL", "slow"))


class Tag(models.Model):
    """Free-text labels for queries and dashboards (lower-case, so 'Sales' and 'sales' are one tag)."""
    name = models.CharField(max_length=40, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @staticmethod
    def parse(text):
        """'Sales, weekly ,KPI' -> ['kpi', 'sales', 'weekly'] (at most 10, each 40 characters)."""
        names = {t.strip().lower()[:40] for t in (text or "").replace(";", ",").split(",")}
        return sorted(n for n in names if n)[:10]

    @classmethod
    def for_text(cls, text):
        """Comma-separated text -> Tag objects (created on first use)."""
        return [cls.objects.get_or_create(name=n)[0] for n in cls.parse(text)]


class DataSource(models.Model):
    """A MySQL server people can query. "Default" reads MYSQL_* from .env (nothing secret stored here);
    others keep their password encrypted with DATA_SOURCE_KEY."""

    name = models.CharField(max_length=100, unique=True)
    use_env = models.BooleanField("uses .env MYSQL_* settings", default=False, editable=False)
    host = models.CharField(max_length=255, blank=True)
    port = models.PositiveIntegerField(default=3306)
    user = models.CharField("MySQL user", max_length=100, blank=True, help_text="A SELECT-only login.")
    password_encrypted = models.TextField(blank=True, editable=False)
    default_database = models.CharField(max_length=64, blank=True)
    allowed_databases = models.CharField(max_length=1000, blank=True,
                                         help_text="Comma-separated list shown in the database picker; empty = every database this login can see. "
                                                   "This is not a security limit: SQL can still name other databases "
                                                   "(db.table). Restrict access with MySQL GRANTs on this login.")
    active = models.BooleanField(default=True, help_text="Untick to stop all queries on this source.")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-use_env", "name"]
        constraints = [models.UniqueConstraint(fields=["use_env"], condition=models.Q(use_env=True),
                                               name="one_env_source")]

    def __str__(self):
        return self.name

    @property
    def key(self):
        """Short id used in locations, cache keys and fingerprints. Default (.env) is "" (unchanged)."""
        return "" if self.use_env else f"s{self.pk}"


class Query(models.Model):
    CHARTS = [("table", "Table"), ("bar", "Bar"), ("stacked", "Stacked bar"), ("hbar", "Horizontal bar"),
              ("line", "Line"), ("area", "Area"), ("scatter", "Scatter"), ("pie", "Pie"),
              ("number", "Number"), ("counter", "Counter (with change)"), ("pivot", "Pivot table")]
    DRAFT, PENDING, APPROVED, REJECTED = "draft", "pending", "approved", "rejected"
    STATUSES = [(DRAFT, "Draft"), (PENDING, "Pending approval"), (APPROVED, "Approved"), (REJECTED, "Rejected")]

    name = models.CharField(max_length=200)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    data_source = models.ForeignKey(DataSource, null=True, blank=True, on_delete=models.PROTECT,
                                    help_text="Empty = the Default source")
    database = models.CharField(max_length=64, blank=True)
    sql = models.TextField()
    params = models.JSONField(default=list, blank=True, help_text="Parameter definitions for {{ name }} in the SQL")
    chart = models.CharField(max_length=10, choices=CHARTS, default="table")
    x_col = models.CharField("X / label column", max_length=100, blank=True)
    y_col = models.CharField("Y / value column", max_length=300, blank=True,
                             help_text="One column, or several separated by commas (one series each)")
    group_col = models.CharField("Group by column", max_length=100, blank=True,
                                 help_text="Optional: one series per value (bar/line/area), or the pivot's columns")
    updated = models.DateTimeField(auto_now=True)

    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT, db_index=True)
    approved_hash = models.CharField(max_length=64, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="approved_queries")
    approved_at = models.DateTimeField(null=True, blank=True)
    # Health level the approver saw (default values). Other values that make the query heavier than
    # this aren't covered by the approval. Empty = approved before this was recorded.
    approved_level = models.CharField(max_length=20, blank=True)
    review_note = models.TextField(blank=True)
    health_level = models.CharField(max_length=12, blank=True, help_text="Last health check result")
    health_checked_at = models.DateTimeField(null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="queries")
    favorited_by = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="favorite_queries")
    archived_at = models.DateTimeField(null=True, blank=True, db_index=True)
    archived_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    # scheduled refresh (run by `manage.py run_scheduler`)
    SCHEDULES = [("", "Off"), ("15m", "Every 15 minutes"), ("30m", "Every 30 minutes"), ("1h", "Every hour"),
                 ("daily", "Every day at…"), ("weekly", "Every week on…")]
    schedule = models.CharField(max_length=10, choices=SCHEDULES, default="", blank=True)
    schedule_time = models.TimeField(null=True, blank=True, help_text="For daily / weekly (TIME_ZONE)")
    schedule_day = models.PositiveSmallIntegerField(null=True, blank=True, help_text="0 = Monday … 6 = Sunday")
    next_run_at = models.DateTimeField(null=True, blank=True, db_index=True)
    schedule_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["name", "id"]
        verbose_name_plural = "queries"
        indexes = [models.Index(fields=["status", "approved_hash"], name="query_status_hash"),
                   models.Index(fields=["-updated"], name="query_updated")]
        permissions = [
            ("run_adhoc", "Can run SQL in the editor"),
            ("approve_query", "Can approve queries"),
            ("use_ai", "Can use AI analysis"),
            ("download_data", "Can download query results"),
        ]

    def __str__(self):
        return self.name

    @property
    def param_name_list(self):
        return [p.get("name") for p in (self.params or []) if isinstance(p, dict)]

    @property
    def param_names(self):
        return ",".join(self.param_name_list)

    @property
    def location(self):
        """Data source + database, e.g. "counselqueue" (Default source) or "s3::analytics"."""
        return location(self.data_source.key if self.data_source_id else "", self.database)

    @property
    def fingerprint(self):
        return fingerprint(self.location, self.sql)

    @property
    def is_approved(self):
        """Approved AND the SQL/database are exactly what was approved."""
        return self.status == self.APPROVED and self.approved_hash == self.fingerprint

    @property
    def health_label(self):
        return {"fast": "Fast", "moderate": "Moderate", "slow": "Slow", "choke": "Will choke",
                UNESTIMATED: "Can't estimate"}.get(self.health_level, "Not checked")

    @property
    def heavy(self):
        return is_heavy(self.health_level)

    @property
    def blocked(self):
        """Heavy and not approved: nobody runs it from dashboards until an approver says yes."""
        return self.heavy and not self.is_approved

    @property
    def approval_state(self):
        """(css class, label) for badges. Approval only matters for heavy queries."""
        if not self.health_level:
            return "draft", "Not checked yet"
        if not self.heavy:
            return "free", "No approval needed"
        if self.is_approved:
            return "approved", "Approved"
        return {self.PENDING: ("pending", "Pending approval"),
                self.REJECTED: ("rejected", "Rejected")}.get(self.status, ("needs", "Needs approval"))


# ---------------------------------------------------------------- logs are kept forever
class LogProtected(Exception):
    """Raised on any attempt to change or delete a log row."""


class NoDeleteQuerySet(models.QuerySet):
    def delete(self):
        raise LogProtected("Logs are kept forever and can't be deleted.")


class AppendOnlyQuerySet(NoDeleteQuerySet):
    """Bulk edits are refused too, except the model's LINK_FIELDS (e.g. attaching an AI review)."""

    def update(self, **kwargs):
        if not set(kwargs) <= set(getattr(self.model, "LINK_FIELDS", ())):
            raise LogProtected("Log entries can't be changed once written.")
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        raise LogProtected("Log entries can't be changed once written.")


class NoDeleteModel(models.Model):
    """Rows can't be deleted (one by one or in bulk)."""
    objects = NoDeleteQuerySet.as_manager()

    class Meta:
        abstract = True

    def delete(self, *args, **kwargs):
        raise LogProtected("Logs are kept forever and can't be deleted.")


class AppendOnlyModel(NoDeleteModel):
    """Log rows: written once, never edited or deleted (one by one or in bulk). The real guarantee in
    production is the database login (see deploy/aws/README.md); this stops mistakes in code."""
    objects = AppendOnlyQuerySet.as_manager()
    LINK_FIELDS = ()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise LogProtected("Log entries can't be changed once written.")
        super().save(*args, **kwargs)


class QueryReview(AppendOnlyModel):
    """Audit trail of every approval action."""
    LINK_FIELDS = ("analysis_id", "analysis")

    ACTIONS = [(a, a) for a in ("edited", "requested", "approved", "rejected", "revoked", "reset", "grandfathered")]

    # SET_NULL + name snapshot: deleting a query keeps its approval history.
    query = models.ForeignKey(Query, null=True, blank=True, on_delete=models.SET_NULL, related_name="reviews")
    query_name = models.CharField(max_length=200, blank=True)
    action = models.CharField(max_length=15, choices=ACTIONS)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    note = models.TextField(blank=True)
    sql_hash = models.CharField(max_length=64, blank=True)
    analysis = models.ForeignKey("QueryAnalysis", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="AI review produced when approval was requested")
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]

    def save(self, *args, **kwargs):
        if not self.query_name and self.query_id:
            self.query_name = self.query.name[:200]
        super().save(*args, **kwargs)


class QueryAnalysis(AppendOnlyModel):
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


class QueryRun(AppendOnlyModel):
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
    override = models.BooleanField(default=False, help_text="Approver ran a heavy query without approval")
    params = models.JSONField(default=dict, blank=True)
    source = models.CharField(max_length=10, default="editor", blank=True,
                              help_text="editor / dashboard / scheduler")
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["sql_hash", "ok", "created"], name="run_hash_ok_created"),
                   models.Index(fields=["user", "created"], name="run_user_created")]


class Dashboard(models.Model):
    """A named page of widgets. Drafts are visible to their owner only until published."""

    REFRESH = [(0, "Off"), (300, "Every 5 min"), (900, "Every 15 min"), (3600, "Every hour")]

    name = models.CharField(max_length=200)
    description = models.CharField(max_length=500, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="dashboards")
    published = models.BooleanField(default=False, help_text="Visible to everyone. Drafts: owner only.")
    auto_refresh = models.PositiveIntegerField(choices=REFRESH, default=0)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="dashboards")
    next_run_at = models.DateTimeField(null=True, blank=True, db_index=True,
                                       help_text="Auto-refresh also refreshes the widgets on the server")
    filters = models.JSONField(default=list, blank=True,
                               help_text="[{name, label}]: parameters shown as filters at the top")
    favorited_by = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="favorite_dashboards")
    archived_at = models.DateTimeField(null=True, blank=True, db_index=True)
    archived_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")

    class Meta:
        ordering = ["name", "id"]
        indexes = [models.Index(fields=["published", "name"], name="dashboard_published_name")]

    def __str__(self):
        return self.name


class Widget(models.Model):
    """One saved query (or a text box) on a dashboard. Chart settings default to the query's own."""

    WIDTHS = [(2, "Small (⅓)"), (3, "Medium (½)"), (4, "Large (⅔)"), (6, "Full width")]
    KINDS = [("query", "Query"), ("text", "Text")]

    dashboard = models.ForeignKey(Dashboard, on_delete=models.CASCADE, related_name="widgets")
    kind = models.CharField(max_length=10, choices=KINDS, default="query")
    query = models.ForeignKey(Query, null=True, blank=True, on_delete=models.CASCADE, related_name="widgets")
    text = models.TextField(blank=True, help_text="Markdown (for text widgets)")
    title = models.CharField(max_length=200, blank=True, help_text="Blank: the query's name")
    chart = models.CharField(max_length=10, choices=Query.CHARTS, blank=True, help_text="Blank: the query's chart")
    x_col = models.CharField(max_length=100, blank=True)
    y_col = models.CharField(max_length=300, blank=True)
    group_col = models.CharField(max_length=100, blank=True)
    width = models.PositiveSmallIntegerField(choices=WIDTHS, default=3)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        return self.title or (self.query.name if self.query_id else "")

    @property
    def display_chart(self):
        return self.chart or self.query.chart

    @property
    def display_x(self):
        return self.x_col or self.query.x_col

    @property
    def display_y(self):
        return self.y_col or self.query.y_col

    @property
    def display_group(self):
        return self.group_col or self.query.group_col

    @property
    def html(self):
        """Text widget: Markdown -> safe HTML (no scripts, no event handlers)."""
        from .markup import markdown_html
        return markdown_html(self.text)


class DownloadLog(AppendOnlyModel):
    """Every download attempt: who, what, which format, how many rows, and whether it worked."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    query = models.ForeignKey(Query, null=True, blank=True, on_delete=models.SET_NULL)
    database = models.CharField(max_length=64, blank=True)
    sql = models.TextField()
    sql_hash = models.CharField(max_length=64, blank=True, db_index=True)
    fmt = models.CharField("format", max_length=8)
    rows = models.PositiveIntegerField(default=0)
    bytes = models.PositiveBigIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    ok = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["user", "created"], name="download_user_created")]


# ---------------------------------------------------------------- sign-in (Google SSO only)
class SSOIdentity(models.Model):
    """The Google account (stable `sub`) a user signs in with. Linked at the first sign-in."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sso")
    provider = models.CharField(max_length=20, default="google")
    subject = models.CharField("Google account ID", max_length=255)
    email = models.EmailField(blank=True)
    hd = models.CharField("Workspace domain", max_length=255, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "linked Google account"
        constraints = [models.UniqueConstraint(fields=["provider", "subject"], name="sso_unique_subject")]

    def __str__(self):
        return f"{self.email} ({self.provider})"


class LoginLink(NoDeleteModel):
    """One-time emergency sign-in link (manage.py sso_login_link). Only a hash of the token is kept."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    used_ip = models.GenericIPAddressField(null=True, blank=True)
    created_by = models.CharField(max_length=150, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]


class LoginEvent(AppendOnlyModel):
    """Audit trail of sign-ins, refusals and sign-outs. Never holds tokens or secrets."""

    GOOGLE, LINK, LOGOUT, ADMIN_SIGNOUT, LINK_ISSUED = "google", "link", "logout", "admin_signout", "link_issued"
    METHODS = [(GOOGLE, "Google sign-in"), (LINK, "One-time link"), (LOGOUT, "Log out"),
               (ADMIN_SIGNOUT, "Signed out by admin"), (LINK_ISSUED, "Link issued")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    email = models.CharField(max_length=254, blank=True)
    hd = models.CharField("Workspace domain", max_length=255, blank=True)
    method = models.CharField(max_length=20, choices=METHODS)
    ok = models.BooleanField(default=False)
    reason = models.CharField(max_length=40, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]



class AuditLog(AppendOnlyModel):
    """Who changed what: people and roles, queries, dashboards, ownership. Kept forever."""

    SOURCES = [("web", "App"), ("admin", "Admin panel"), ("command", "Server command"),
               ("migration", "Upgrade"), ("system", "System")]

    created = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+")
    actor_label = models.CharField("by", max_length=254, blank=True)
    action = models.CharField(max_length=40, db_index=True)
    target_type = models.CharField(max_length=20, blank=True, db_index=True)
    target_id = models.CharField(max_length=40, blank=True)
    target_label = models.CharField("target", max_length=254, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    source = models.CharField(max_length=10, choices=SOURCES, default="system")

    class Meta:
        ordering = ["-created", "-id"]
        verbose_name = "audit log entry"
        verbose_name_plural = "audit log"

    def __str__(self):
        return f"{self.created:%Y-%m-%d %H:%M} {self.actor_label} {self.action} {self.target_label}"



class QueryVersion(AppendOnlyModel):
    """Every saved version of a query's SQL and settings (written on save when something changed)."""

    query = models.ForeignKey(Query, null=True, on_delete=models.SET_NULL, related_name="versions")
    query_name = models.CharField(max_length=200, blank=True)
    number = models.PositiveIntegerField()
    name = models.CharField(max_length=200)
    location = models.CharField(max_length=140, blank=True)
    sql = models.TextField()
    params = models.JSONField(default=list, blank=True)
    chart = models.CharField(max_length=10, blank=True)
    x_col = models.CharField(max_length=100, blank=True)
    y_col = models.CharField(max_length=100, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="+")
    author_label = models.CharField(max_length=254, blank=True)
    note = models.CharField(max_length=200, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [models.UniqueConstraint(fields=["query", "number"], name="query_version_number")]


class Snippet(models.Model):
    """Reusable SQL: type the trigger in the editor and press Tab, or pick it from Insert snippet."""

    trigger = models.SlugField(max_length=40, unique=True,
                               help_text="What you type in the editor, e.g. last_week (letters, numbers, - and _).")
    description = models.CharField(max_length=200, blank=True)
    sql = models.TextField("SQL")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="snippets")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["trigger"]

    def __str__(self):
        return self.trigger



class QueryResult(models.Model):
    """Latest result of a scheduled run, per query and parameter values (compressed JSON).
    Dashboards show it ("updated 12 min ago") instead of running the query on every view."""

    query = models.ForeignKey(Query, on_delete=models.CASCADE, related_name="results")
    params_key = models.CharField(max_length=20, default="-")
    fingerprint = models.CharField(max_length=64)
    data = models.BinaryField()
    row_count = models.PositiveIntegerField(default=0)
    bytes = models.PositiveIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    ran_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["query", "params_key"], name="one_result_per_values")]


class Alert(models.Model):
    """Tell people (email / Slack) when a scheduled query's value crosses a line."""

    OPS = [("gt", "is greater than"), ("gte", "is at least"), ("lt", "is less than"), ("lte", "is at most"),
           ("eq", "equals"), ("ne", "does not equal"), ("changed", "changes"), ("no_rows", "returns no rows")]
    STATES = [("unknown", "Unknown"), ("ok", "OK"), ("triggered", "Triggered")]
    NOTIFY = [("once", "Once, until it is back to normal"), ("each", "Every time it is checked")]

    name = models.CharField(max_length=200)
    query = models.ForeignKey(Query, on_delete=models.PROTECT, related_name="alerts")
    column = models.CharField(max_length=100, blank=True, help_text="Value of this column in the first row")
    op = models.CharField("condition", max_length=10, choices=OPS, default="gt")
    value = models.CharField(max_length=200, blank=True)
    notify = models.CharField(max_length=10, choices=NOTIFY, default="once")
    rearm_minutes = models.PositiveIntegerField(default=0, help_text="0 = never remind while still triggered")
    emails = models.TextField(blank=True, help_text="Comma-separated email addresses")
    slack_urls = models.TextField(blank=True, help_text="Slack incoming-webhook URLs, one per line")
    active = models.BooleanField(default=True)
    state = models.CharField(max_length=10, choices=STATES, default="unknown")
    last_value = models.CharField(max_length=200, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_notified_at = models.DateTimeField(null=True, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="alerts")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class AlertEvent(AppendOnlyModel):
    """Every alert check that changed state or notified someone (kept forever)."""

    alert = models.ForeignKey(Alert, null=True, on_delete=models.SET_NULL, related_name="events")
    alert_name = models.CharField(max_length=200, blank=True)
    state = models.CharField(max_length=10)
    value = models.CharField(max_length=200, blank=True)
    message = models.TextField(blank=True)
    delivered = models.JSONField(default=dict, blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created"]
