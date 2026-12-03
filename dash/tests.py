import json

from django.contrib.auth.models import Group, User
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .models import DownloadLog, Query, QueryAnalysis, QueryReview, QueryRun, fingerprint
from .runner import QueryError, check_sql

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "tests"}}

# Tests use the shipped defaults, whatever the local .env says (e.g. a lowered HEALTH_WARN_ROWS).
_DEFAULTS = override_settings(
    HEALTH_WARN_ROWS=1_000_000, HEALTH_DANGER_ROWS=20_000_000, APPROVAL_LEVEL="slow",
    LIMIT_ROWS=1000, MAX_RESULT_ROWS=100_000, MAX_RESULT_MB=50, RESULT_HINT_ROWS=10_000, RESULT_CACHE_MAX_MB=5,
    DOWNLOAD_MAX_MB=1024, DOWNLOAD_CONCURRENCY=2, DOWNLOAD_RATE_PER_HOUR=60)


def setUpModule():
    _DEFAULTS.enable()


def tearDownModule():
    _DEFAULTS.disable()


class HistoryAndScopeTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="pw")
        self.other = User.objects.create_user("other", password="pw")
        analysts = Group.objects.get(name="Analysts")
        self.me.groups.add(analysts)
        self.other.groups.add(analysts)
        Query.objects.create(name="mine-q", sql="SELECT 1", owner=self.me)
        Query.objects.create(name="other-q", sql="SELECT 2", owner=self.other,
                             status=Query.APPROVED, approved_hash=fingerprint("", "SELECT 2"))
        QueryRun.objects.create(user=self.me, sql="SELECT 'mine-run'")
        QueryRun.objects.create(user=self.other, sql="SELECT 'other-run'", ok=False, error="boom")
        self.client.force_login(self.me)

    def get(self, url):
        return self.client.get(url, HTTP_HOST="localhost").content.decode()

    def test_query_scopes(self):
        for scope, yes, no in [("mine", "mine-q", "other-q"), ("others", "other-q", "mine-q")]:
            html = self.get(f"/queries/?scope={scope}")
            self.assertIn(yes, html)
            self.assertNotIn(no, html)
        html = self.get("/queries/?scope=all")
        self.assertIn("mine-q", html)
        self.assertIn("other-q", html)

    def test_history_scopes_and_status(self):
        self.assertNotIn("other-run", self.get("/history/?scope=mine"))
        self.assertNotIn("mine-run", self.get("/history/?scope=others"))
        failed = self.get("/history/?status=error")
        self.assertIn("other-run", failed)
        self.assertNotIn("mine-run", failed)

    def test_editor_run_is_logged_even_when_blocked(self):
        self.client.post("/api/run/", json.dumps({"sql": "DROP TABLE x"}),
                         content_type="application/json", HTTP_HOST="localhost")
        run = QueryRun.objects.filter(user=self.me).first()
        self.assertEqual(run.sql, "DROP TABLE x")
        self.assertFalse(run.ok)

    def test_cannot_delete_or_overwrite_others_query(self):
        theirs = Query.objects.get(name="other-q")
        r = self.client.post(f"/query/{theirs.pk}/delete/", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 403)
        self.client.post(f"/query/{theirs.pk}/", {"name": "hijack", "sql": "SELECT 9", "chart": "table",
                                                   }, HTTP_HOST="localhost")
        theirs.refresh_from_db()
        self.assertEqual((theirs.name, theirs.owner), ("other-q", self.other))   # untouched
        self.assertEqual(Query.objects.get(name="hijack").owner, self.me)         # saved as my copy

    def test_owner_can_archive_nothing_is_deleted(self):
        mine = Query.objects.get(name="mine-q")
        self.client.post(f"/query/{mine.pk}/delete/", HTTP_HOST="localhost")      # old URL: archives now
        mine.refresh_from_db()
        self.assertIsNotNone(mine.archived_at)
        self.assertNotIn("<b>mine-q</b>", self.get("/queries/?scope=mine"))
        self.assertIn("<b>mine-q</b>", self.get("/queries/?scope=archived"))

    def test_new_query_owned_by_creator(self):
        self.client.post("/query/new/", {"name": "n", "sql": "SELECT 1", "chart": "table"},
                         HTTP_HOST="localhost")
        self.assertEqual(Query.objects.get(name="n").owner, self.me)


class RowLimitTests(TestCase):
    def test_adds_limit_when_missing(self):
        from django.conf import settings
        from .runner import with_row_limit
        from .runner import guarded_sql
        self.assertTrue(with_row_limit("SELECT * FROM t", 7).endswith("LIMIT 7"))
        self.assertIn("\nLIMIT", with_row_limit("SELECT * FROM t -- trailing comment", 7))
        self.assertTrue(guarded_sql("SELECT * FROM t").endswith(f"LIMIT {settings.MAX_RESULT_ROWS + 1}"))
        self.assertTrue(guarded_sql("SELECT * FROM t", limit=True).endswith(f"LIMIT {settings.LIMIT_ROWS}"))

    def test_keeps_existing_limit_and_non_select(self):
        from .runner import with_row_limit
        for sql in ["SELECT * FROM t LIMIT 10", "SELECT * FROM t LIMIT 5, 10",
                    "SELECT * FROM t limit 10 offset 20", "SHOW TABLES", "DESCRIBE t"]:
            self.assertEqual(with_row_limit(sql, 7), sql)


class CheckSqlTests(TestCase):
    def test_allows_select(self):
        self.assertEqual(check_sql("SELECT 1;"), "SELECT 1")

    def test_allows_with_and_comments(self):
        check_sql("-- note\nWITH a AS (SELECT 1) SELECT * FROM a")

    def test_blocks_writes(self):
        for sql in ["DELETE FROM t", "UPDATE t SET a=1", "DROP TABLE t", "INSERT INTO t VALUES (1)"]:
            with self.assertRaises(QueryError):
                check_sql(sql)

    def test_blocks_file_access_locks_and_system_schemas(self):
        for sql in ["SELECT 1 INTO OUTFILE '/tmp/x'", "SELECT * FROM t INTO DUMPFILE '/tmp/y'",
                    "SELECT LOAD_FILE('/etc/passwd')", "SELECT 1 /*!50000 INTO OUTFILE '/tmp/z' */",
                    "SELECT * FROM t FOR UPDATE", "SELECT * FROM t LOCK IN SHARE MODE",
                    "SELECT SLEEP(100)", "SELECT * FROM mysql.user", "SELECT * FROM `mysql`.`user`",
                    "SELECT * FROM performance_schema.threads", "SELECT * FROM sys.version"]:
            with self.assertRaises(QueryError, msg=sql):
                check_sql(sql)

    def test_comments_cannot_hide_forbidden_sql(self):
        for sql in ["SELECT 1 INTO/**/OUTFILE '/tmp/x'", "SELECT 1 INTO -- c\nOUTFILE '/tmp/x'",
                    "SELECT 1 INTO # c\nOUTFILE '/tmp/x'", "SELECT LOAD_FILE/**/('/etc/passwd')",
                    "SELECT * FROM mysql/**/.user", "SELECT * FROM mysql . user",
                    "SELECT * FROM `mysql` -- c\n.`user`", "SELECT SLEEP/* x */(5)"]:
            with self.assertRaises(QueryError, msg=repr(sql)):
                check_sql(sql)

    def test_parser_differences_fail_closed(self):
        for sql in ["SELECT 1 --a INTO OUTFILE '/tmp/x'",       # MySQL: code; sqlparse: comment
                    "SELECT 1--1",                               # ambiguous dashes refused outright
                    "SELECT * FROM t WHERE note = 'x' INTO OUTFILE '/tmp/x'"]:
            with self.assertRaises(QueryError, msg=repr(sql)):
                check_sql(sql)

    def test_ambiguous_constructs_refused(self):
        for sql in ["SELECT 1 /* block comment */ FROM dual", "SELECT /*+ hint */ 1",
                    "SELECT 'a\\' INTO OUTFILE '/tmp/x' -- '", "SELECT 'it\\'s'"]:
            with self.assertRaises(QueryError, msg=repr(sql)):
                check_sql(sql)

    def test_mysql_lexer_differentials_closed(self):
        for sql in ["SELECT $$, 1 INTO -- $$\nOUTFILE '/tmp/x'",   # sqlparse: $$..$$ string; MySQL: not
                    "SELECT 1 INTO #x\nOUTFILE '/tmp/x'",            # '#' comment hiding the gap
                    "SELECT * FROM \"mysql\".user",                   # ANSI_QUOTES identifier
                    "SELECT 1\x0bINTO OUTFILE '/tmp/x'",              # control character
                    "SELECT 'a''' INTO -- x\nOUTFILE '/tmp/x'"]:      # string with '' closes, then the gap
            with self.assertRaises(QueryError, msg=repr(sql)):
                check_sql(sql)

    def test_forbidden_words_inside_mysql_strings_are_data(self):
        # MySQL reads '' as an escaped quote, so INTO -- here is inside the string: harmless.
        check_sql("SELECT 'a'' INTO -- '\nAS label")

    def test_limit_detected_before_trailing_comment(self):
        from .runner import with_row_limit
        self.assertEqual(with_row_limit("SELECT * FROM t LIMIT 5 -- note", 7), "SELECT * FROM t LIMIT 5 -- note")

    def test_explain_analyze_is_blocked(self):
        """EXPLAIN ANALYZE executes the query: it would bypass the heavy-query approval."""
        for sql in ["EXPLAIN ANALYZE SELECT * FROM big a, big b", "explain\nanalyze select 1",
                    "DESC ANALYZE SELECT 1", "-- note\nEXPLAIN ANALYZE SELECT 1", "DESCRIBE ANALYZE SELECT 1"]:
            with self.assertRaises(QueryError, msg=sql):
                check_sql(sql)
        for sql in ["; EXPLAIN ANALYZE SELECT 1", ";;\n EXPLAIN ANALYZE SELECT 1", "-- x\n;EXPLAIN ANALYZE SELECT 1",
                    "; ; DESC ANALYZE SELECT 1"]:       # leading empty statements must not hide it
            with self.assertRaises(QueryError, msg=sql):
                check_sql(sql)
        for sql in ["EXPLAIN SELECT 1", "EXPLAIN FORMAT=JSON SELECT 1", "DESCRIBE t", "SELECT 1 AS analyze_me"]:
            check_sql(sql)

    def test_normal_comments_and_quotes_still_work(self):
        check_sql("SELECT 1 -- a normal comment\nFROM dual")
        check_sql("SELECT 1 # hash comment\nFROM dual")
        check_sql("SELECT 'it''s' AS quoted")

    def test_information_schema_still_allowed(self):
        check_sql("SELECT table_name FROM information_schema.tables")

    def test_blocks_multiple_statements(self):
        with self.assertRaises(QueryError):
            check_sql("SELECT 1; DROP TABLE t")


def fake_analyze(sql, database=None, limit=False, guard=True, bound=None):
    """Test double for the health check: SQL mentioning 'big' is heavy (Will choke)."""
    heavy = "big" in (sql or "").lower()
    return {"level": "choke" if heavy else "fast", "label": "Will choke" if heavy else "Fast", "estimate": "",
            "findings": [], "tables": [], "examined_rows": 10**9 if heavy else 1}


RESULT = {"columns": ["x"], "rows": [[1]], "row_count": 1, "bytes": 8, "limited": False}


@override_settings(CACHES=LOCMEM)
class ApprovalTests(TestCase):
    """Saving is free; heavy queries need maker-checker approval before anyone runs them."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        from . import analyzer, runner
        for target, kw in ((analyzer, {"side_effect": fake_analyze}), (runner, {"return_value": dict(RESULT)})):
            p = patch.object(target, "analyze" if target is analyzer else "run", **kw)
            p.start()
            self.addCleanup(p.stop)
        mk = lambda name, group: User.objects.create_user(name, password="pw") if not group else \
            self._in(User.objects.create_user(name, password="pw"), group)
        self.viewer = mk("viewer", "Viewers")
        self.analyst = mk("analyst", "Analysts")
        self.approver = mk("approver", "Approvers")
        self.approver2 = mk("approver2", "Approvers")
        self.q = Query.objects.create(name="heavy-q", sql="SELECT * FROM big", owner=self.analyst,
                                      health_level="choke")
        self.light = Query.objects.create(name="light-q", sql="SELECT 1", owner=self.analyst, health_level="fast")

    def _in(self, user, group):
        user.groups.add(Group.objects.get(name=group))
        return user

    def as_(self, user):
        client = Client()          # one browser per user: no shared cookies/messages
        client.force_login(user)
        return client

    def post(self, user, url, data=None):
        data = dict(data or {})
        if url.endswith("/decide/") and "sql_hash" not in data:   # the SQL the reviewer was shown
            data["sql_hash"] = Query.objects.get(pk=int(url.split("/")[2])).fingerprint
        return self.as_(user).post(url, data, HTTP_HOST="localhost")

    def get(self, user, url):
        return self.as_(user).get(url, HTTP_HOST="localhost")

    def run_sql(self, user, sql="SELECT 1", **extra):
        return self.as_(user).post("/api/run/", json.dumps({"sql": sql, **extra}),
                                   content_type="application/json", HTTP_HOST="localhost")

    def saved(self, user, q=None):
        return self.get(user, f"/api/query/{(q or self.q).pk}/").status_code

    def _approve(self):
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        self.post(self.approver, f"/query/{self.q.pk}/decide/", {"action": "approve"})
        self.q.refresh_from_db()

    # ---- who sees / runs what
    def test_viewer_cannot_run_editor_sql_or_write(self):
        self.assertEqual(self.run_sql(self.viewer).status_code, 403)
        self.assertEqual(self.get(self.viewer, "/query/new/").status_code, 403)
        self.assertEqual(self.post(self.viewer, "/query/new/", {"name": "x", "sql": "SELECT 1",
                                                               "chart": "table"}).status_code, 403)

    def test_saving_needs_no_approval_light_query_runs_for_everyone(self):
        r = self.post(self.analyst, "/query/new/", {"name": "new-light", "sql": "SELECT 2", "chart": "table"})
        new = Query.objects.get(name="new-light")
        self.assertEqual((r.status_code, new.status, new.health_level), (302, Query.DRAFT, "fast"))
        self.assertEqual(new.approval_state[0], "free")
        for user in (self.viewer, self.analyst, self.approver):
            self.assertEqual(self.saved(user, new), 200)
        self.assertIn("new-light", self.get(self.viewer, "/queries/").content.decode())
        self.assertEqual(self.get(self.viewer, f"/query/{new.pk}/").status_code, 200)       # read-only page

    def test_heavy_unapproved_query_runs_for_nobody_from_saved(self):
        for user in (self.viewer, self.analyst, self.approver):      # even the owner and approvers
            self.assertEqual(self.saved(user), 409)
        self.assertEqual(self.get(self.viewer, f"/query/{self.q.pk}/").status_code, 200)   # can still look
        self.assertIn("heavy-q", self.get(self.viewer, "/queries/").content.decode())

    def test_saving_heavy_sql_marks_it_needing_approval(self):
        self.post(self.analyst, f"/query/{self.light.pk}/", {"name": "light-q", "sql": "SELECT * FROM big2",
                                                            "chart": "table"})
        self.light.refresh_from_db()
        self.assertEqual((self.light.health_level, self.light.approval_state[0]), ("choke", "needs"))
        self.assertEqual(self.saved(self.viewer, self.light), 409)

    def test_full_flow_heavy_query(self):
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.PENDING)
        self.assertEqual(self.saved(self.viewer), 409)
        self.post(self.approver, f"/query/{self.q.pk}/decide/", {"action": "approve", "note": "ok at night"})
        self.q.refresh_from_db()
        self.assertTrue(self.q.is_approved)
        self.assertEqual(self.q.approved_by, self.approver)
        self.assertEqual(self.saved(self.viewer), 200)
        # The same approved SQL typed in the editor runs too (trailing ';' and spaces don't matter).
        self.assertEqual(self.run_sql(self.analyst, "SELECT * FROM big ;  ").status_code, 200)

    def test_light_query_request_is_refused(self):
        self.post(self.analyst, f"/query/{self.light.pk}/request-approval/")
        self.light.refresh_from_db()
        self.assertEqual(self.light.status, Query.DRAFT)

    def test_editor_gate_analyst_needs_approval_approver_confirms(self):
        r = self.run_sql(self.analyst, "SELECT * FROM big_other")
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()["needs_approval"])
        self.assertFalse(r.json()["saved"])
        self.assertEqual(self.run_sql(self.analyst, "SELECT * FROM big_other", confirm_risk=True).status_code, 409)
        r = self.run_sql(self.approver, "SELECT * FROM big_other")
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()["needs_confirm"])
        self.assertEqual(self.run_sql(self.approver, "SELECT * FROM big_other", confirm_risk=True).status_code, 200)
        self.assertTrue(QueryRun.objects.get(user=self.approver).override)
        self.assertEqual(self.run_sql(self.analyst, "SELECT 1").status_code, 200)        # light: no gate
        self.assertFalse(QueryRun.objects.get(user=self.analyst).override)

    def test_editor_gate_offers_request_for_owners_saved_query(self):
        r = self.run_sql(self.analyst, self.q.sql, query_id=self.q.pk)
        self.assertEqual((r.status_code, r.json()["saved"], r.json()["can_request"]), (409, True, True))
        r = self.as_(self.approver2).post("/api/run/", json.dumps({"sql": self.q.sql, "query_id": self.q.pk}),
                                          content_type="application/json", HTTP_HOST="localhost")
        self.assertTrue(r.json()["needs_confirm"])

    # ---- maker-checker
    def test_cannot_approve_own_query(self):
        own = Query.objects.create(name="mine", sql="SELECT * FROM big", owner=self.approver, status=Query.PENDING,
                                   health_level="choke")
        self.post(self.approver, f"/query/{own.pk}/decide/", {"action": "approve"})
        own.refresh_from_db()
        self.assertEqual(own.status, Query.PENDING)

    def test_analyst_cannot_approve(self):
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        other = self._in(User.objects.create_user("o", password="pw"), "Analysts")
        self.post(other, f"/query/{self.q.pk}/decide/", {"action": "approve"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.PENDING)

    def test_only_owner_requests(self):
        self.post(self.approver, f"/query/{self.q.pk}/request-approval/")
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.DRAFT)

    def test_reject_needs_note(self):
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        self.post(self.approver, f"/query/{self.q.pk}/decide/", {"action": "reject"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.PENDING)
        self.post(self.approver, f"/query/{self.q.pk}/decide/", {"action": "reject", "note": "add a LIMIT"})
        self.q.refresh_from_db()
        self.assertEqual((self.q.status, self.q.review_note), (Query.REJECTED, "add a LIMIT"))

    def test_editing_sql_resets_approval(self):
        self._approve()
        self.post(self.analyst, f"/query/{self.q.pk}/", {"name": "heavy-q", "sql": "SELECT * FROM big2",
                                                       "chart": "table"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.DRAFT)
        self.assertFalse(self.q.is_approved)
        self.assertEqual(self.saved(self.viewer), 409)

    def test_editing_to_light_sql_needs_nothing(self):
        self._approve()
        self.post(self.analyst, f"/query/{self.q.pk}/", {"name": "heavy-q", "sql": "SELECT 5", "chart": "table"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.approval_state[0], "free")
        self.assertEqual(self.saved(self.viewer), 200)

    def test_renaming_keeps_approval(self):
        self._approve()
        self.post(self.analyst, f"/query/{self.q.pk}/", {"name": "renamed", "sql": "SELECT * FROM big",
                                                       "chart": "bar"})
        self.q.refresh_from_db()
        self.assertTrue(self.q.is_approved)

    def test_sql_changed_outside_app_is_not_trusted(self):
        self._approve()
        Query.objects.filter(pk=self.q.pk).update(sql="SELECT * FROM big3")   # e.g. edited via admin/DB
        self.q.refresh_from_db()
        self.assertFalse(self.q.is_approved)
        self.assertEqual(self.saved(self.viewer), 409)

    def test_revoke_is_immediate(self):
        self._approve()
        self.assertEqual(self.saved(self.viewer), 200)
        self.post(self.approver2, f"/query/{self.q.pk}/decide/", {"action": "revoke", "note": "too heavy"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.DRAFT)
        self.assertEqual(self.saved(self.viewer), 409)

    def test_approvals_page_for_approvers_only_and_lists_heavy_only(self):
        Query.objects.create(name="old-light-pending", sql="SELECT 3", owner=self.analyst, status=Query.PENDING)
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        self.assertEqual(self.get(self.analyst, "/approvals/").status_code, 403)
        page = self.get(self.approver, "/approvals/").content.decode()
        self.assertIn("heavy-q", page)
        self.assertNotIn("old-light-pending", page)

    def test_audit_trail(self):
        self._approve()
        actions = list(self.q.reviews.order_by("created").values_list("action", flat=True))
        self.assertEqual(actions, ["requested", "approved"])   # q was created directly, not via the editor

    def test_decision_on_changed_sql_is_refused(self):
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        seen = Query.objects.get(pk=self.q.pk).fingerprint
        # Owner edits (resets to draft) and re-requests while the approver still has the old page open.
        self.post(self.analyst, f"/query/{self.q.pk}/", {"name": "heavy-q", "sql": "SELECT * FROM big666",
                                                       "chart": "table"})
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        self.post(self.approver, f"/query/{self.q.pk}/decide/", {"action": "approve", "sql_hash": seen})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.PENDING)     # not approved: approver never saw the new SQL

    def test_history_needs_analyst(self):
        self.assertEqual(self.get(self.viewer, "/history/").status_code, 403)
        self.assertEqual(self.get(self.analyst, "/history/").status_code, 200)

    def test_admin_cannot_set_approval_fields(self):
        from .admin import QueryAdmin
        self.assertTrue({"status", "approved_hash", "approved_by"} <= set(QueryAdmin.readonly_fields))

    def test_requester_cannot_decide_even_if_owner_changes(self):
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        Query.objects.filter(pk=self.q.pk).update(owner=self.approver2)      # ownership moved after the request
        self._in(self.analyst, "Approvers")
        self.post(self.analyst, f"/query/{self.q.pk}/decide/", {"action": "approve"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.PENDING)

    def test_editor_of_sql_cannot_approve_it(self):
        self.approver.is_staff = True              # staff can edit anyone's query
        self.approver.save()
        self.post(self.approver, f"/query/{self.q.pk}/", {"name": "heavy-q", "sql": "SELECT 'approver' FROM big",
                                                        "chart": "table"})
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        self.post(self.approver, f"/query/{self.q.pk}/decide/", {"action": "approve"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.PENDING)
        self.post(self.approver2, f"/query/{self.q.pk}/decide/", {"action": "approve"})   # someone else can
        self.q.refresh_from_db()
        self.assertTrue(self.q.is_approved)

    def test_author_of_same_sql_in_another_query_cannot_approve(self):
        """Approval covers the SQL everywhere, so writing it in your own query (then having it forked
        and submitted by someone else) must not let you approve it."""
        from . import approvals
        own = Query.objects.create(name="approver's", sql=self.q.sql, owner=self.approver, health_level="choke")
        approvals.on_created(own, self.approver)
        self.post(self.analyst, f"/query/{self.q.pk}/request-approval/")
        self.post(self.approver, f"/query/{self.q.pk}/decide/", {"action": "approve"})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.PENDING)
        self.post(self.approver2, f"/query/{self.q.pk}/decide/", {"action": "approve"})
        self.q.refresh_from_db()
        self.assertTrue(self.q.is_approved)

    def test_admin_locks_owner_and_audit_log(self):
        from django.contrib.admin.sites import site
        from .admin import QueryAdmin, QueryReviewAdmin
        self.assertIn("owner", QueryAdmin(Query, site).get_readonly_fields(None, obj=self.q))
        self.assertIn("owner", QueryAdmin(Query, site).get_readonly_fields(None, obj=None))
        self.assertFalse(QueryReviewAdmin(QueryReview, site).has_add_permission(None))

    def test_admin_sql_edit_resets_approval(self):
        from django.contrib.admin.sites import site
        from .admin import QueryAdmin
        self._approve()
        self.q.sql = "SELECT 42 FROM big"
        QueryAdmin(Query, site).save_model(type("R", (), {"user": self.approver})(), self.q, None, True)
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, Query.DRAFT)

    def test_fingerprint_ignores_trailing_semicolons(self):
        self.assertEqual(fingerprint("db", "SELECT 1"), fingerprint("db", "  SELECT 1 ;; \n"))
        self.assertNotEqual(fingerprint("db", "SELECT 1"), fingerprint("db", "SELECT 2"))




def _fixture(name):
    import pathlib
    return json.loads((pathlib.Path(__file__).parent / "fixtures" / f"{name}.json").read_text())


@override_settings(CACHES=LOCMEM)
class AnalyzerTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_parses_both_explain_formats(self):
        from .analyzer import parse_plan
        for v in (1, 2):
            big = parse_plan(_fixture(f"explain_v{v}_cross_big"))
            self.assertGreater(big["examined"], 100_000_000, f"v{v}")
            self.assertLess(parse_plan(_fixture(f"explain_v{v}_limit_scan"), "select * from t limit 1001")["examined"], 2000)
            inner = [n for n in parse_plan(_fixture(f"explain_v{v}_join_noindex"))["nodes"] if n["inner_of_loop"]]
            self.assertTrue(inner, f"v{v} nested-loop inner side detected")

    def test_text_rules_ignore_comments_and_strings(self):
        from .analyzer import _text_findings
        from .runner import _mask
        sql = "SELECT a FROM t WHERE name LIKE '%x' AND DATE(created_at) = '2026-01-01'"
        titles = [f[1] for f in _text_findings(sql, _mask(sql))]
        self.assertIn("LIKE starts with %", titles)
        self.assertIn("Function applied to a column in WHERE", titles)
        quiet = "SELECT a FROM t -- WHERE DATE(x) = 1 OR y\nWHERE note = 'LIKE ''%x'' OR'"
        self.assertEqual([f[1] for f in _text_findings(quiet, _mask(quiet))], [])

    def _analyze_with(self, plan, rows, sql="SELECT name FROM queue_student WHERE status = 'done'"):
        from . import analyzer, runner
        facts = {"table": "queue_student", "rows": rows, "size_mb": 1.0,
                 "indexes": [{"name": "PRIMARY", "columns": ["id"], "unique": True}]}
        with patch.object(runner, "explain", return_value=(plan, sql)), \
             patch.object(runner, "table_facts", return_value=facts):
            return analyzer.analyze(sql, "counselqueue")

    def test_big_full_scan_suggests_index_on_filter_column(self):
        plan = _fixture("explain_v2_join_lookup")
        r = self._analyze_with(plan, rows=5_000_000)
        scan = [f for f in r["findings"] if f["title"].startswith("Full table scan")]
        self.assertTrue(scan)
        self.assertEqual(scan[0]["severity"], "danger")
        self.assertIn("CREATE INDEX idx_queue_student_status", scan[0]["tip"])

    def test_small_tables_are_not_nagged(self):
        r = self._analyze_with(_fixture("explain_v2_join_lookup"), rows=17)
        self.assertEqual(r["level"], "fast")
        self.assertFalse([f for f in r["findings"] if f["title"].startswith("Full table scan")])

    def test_hash_join_without_condition_is_choke(self):
        """MySQL 8.0.18+ runs cross joins / non-equi joins as a hash join: cost is the product."""
        from .analyzer import parse_plan
        for v in (1, 2):
            self.assertGreater(parse_plan(_fixture(f"explain_v{v}_hash_cross"))["examined"], 1_000_000_000, f"v{v}")
        r = self._analyze_with(_fixture("explain_v2_hash_cross"), rows=195_583,
                               sql="SELECT COUNT(*) FROM dummy_100k a, dummy_100k b WHERE a.dummy_status = 1")
        self.assertEqual(r["level"], "choke")
        self.assertEqual(r["findings"][0]["title"], "Join without an equality condition")
        small = self._analyze_with(_fixture("explain_v2_join_lookup"), rows=17)
        self.assertFalse([f for f in small["findings"] if "equality" in f["title"]])

    def test_limit_on_big_table_is_not_heavy(self):
        from .models import is_heavy
        scan = {"operation": "Table scan on queue_student", "access_type": "table", "table_name": "queue_student",
                "schema_name": "counselqueue", "estimated_rows": 5_000_000.0}
        plan = {"query_plan": {"operation": "Limit: 10 row(s)", "access_type": "limit", "limit": 10,
                               "estimated_rows": 10.0, "inputs": [scan]}}
        r = self._analyze_with(plan, rows=5_000_000, sql="SELECT * FROM queue_student LIMIT 10")
        self.assertFalse(is_heavy(r["level"]), r["level"])
        scans = [f for f in r["findings"] if f["title"].startswith("Full table scan")]
        self.assertTrue(all(f["severity"] == "warn" for f in scans))
        # the finding must not contradict the headline "~10 rows to read"
        self.assertTrue(scans and all("stops after ~10 of them" in f["detail"] for f in scans), scans)

    def test_limit_gives_no_credit_with_a_filter_or_join(self):
        """A WHERE filter or a join makes MySQL's 'stops after N rows' estimate unreliable
        (rare matches still scan everything), so LIMIT must not downgrade a big scan."""
        from .models import is_heavy
        scan = {"operation": "Table scan on queue_student", "access_type": "table", "table_name": "queue_student",
                "schema_name": "counselqueue", "estimated_rows": 5_000_000.0}
        filt = {"operation": "Filter: (rare = 1)", "access_type": "filter", "filter_columns": ["rare"],
                "estimated_rows": 500_000.0, "inputs": [scan]}
        plan = {"query_plan": {"operation": "Limit: 10 row(s)", "access_type": "limit", "limit": 10,
                               "estimated_rows": 10.0, "inputs": [filt]}}
        r = self._analyze_with(plan, rows=5_000_000, sql="SELECT * FROM queue_student WHERE rare = 1 LIMIT 10")
        self.assertTrue(is_heavy(r["level"]), r["level"])
        from .analyzer import parse_plan
        joined = {"query_plan": {"operation": "Limit", "access_type": "limit", "limit": 10, "estimated_rows": 10.0,
                                 "inputs": [{"operation": "join", "access_type": "join", "join_algorithm": "hash",
                                             "hash_condition": ["a=b"], "estimated_rows": 5e6,
                                             "inputs": [scan, dict(scan, estimated_rows=100.0)]}]}}
        self.assertGreater(parse_plan(joined)["examined"], 5_000_000)
        self.assertFalse(parse_plan(joined)["early_stop"])

    def test_explain_timeout_is_heavy_but_syntax_error_is_not(self):
        from . import analyzer, runner
        from .models import is_heavy
        # 1345/1142: EXPLAIN refused (e.g. no SHOW VIEW) though the SELECT may still run -> fail closed
        for code, heavy in ((3024, True), (1064, False), (1146, False), (None, False), ("config", False),
                            (1345, True), (1142, True)):
            from django.core.cache import cache
            cache.clear()
            with patch.object(runner, "explain", side_effect=QueryError("x", code)), \
                 patch.object(runner, "schema_version", return_value="v"):
                level = analyzer.analyze(f"SELECT {code}", "counselqueue")["level"]
            self.assertEqual(is_heavy(level), heavy, (code, level))

    @override_settings(APPROVAL_LEVEL="choke")
    def test_approval_level_setting(self):
        from .models import is_heavy
        self.assertEqual([is_heavy(lv) for lv in ("fast", "moderate", "slow", "choke", "unestimated", "unknown")],
                         [False, False, False, True, True, False])

    def test_cross_join_is_choke(self):
        r = self._analyze_with(_fixture("explain_v2_cross_big"), rows=17, sql="SELECT COUNT(*) FROM a, b")
        self.assertEqual(r["level"], "choke")


@override_settings(CACHES=LOCMEM)
class RunGateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("a", password="pw")
        self.user.groups.add(Group.objects.get(name="Analysts"))
        self.client.force_login(self.user)

    def post(self, **body):
        return self.client.post("/api/run/", json.dumps({"sql": "SELECT 1", **body}),
                                content_type="application/json", HTTP_HOST="localhost")

    def test_choke_needs_confirmation_for_approvers(self):
        from . import analyzer, runner
        self.user.groups.add(Group.objects.get(name="Approvers"))
        self.user = User.objects.get(pk=self.user.pk)          # drop the cached permission set
        self.client.force_login(self.user)
        choke = {"level": "choke", "label": "Will choke", "estimate": "", "findings": [], "tables": []}
        with patch.object(analyzer, "analyze", return_value=choke), \
             patch.object(runner, "run", return_value={"columns": ["x"], "rows": [[1]], "row_count": 1, "bytes": 8, "limited": False}) as run:
            r = self.post()
            self.assertEqual(r.status_code, 409)
            self.assertTrue(r.json()["needs_confirm"])
            run.assert_not_called()
            self.assertEqual(QueryRun.objects.count(), 0)
            self.assertEqual(self.post(confirm_risk="yes").status_code, 409)   # only literal true counts
            r = self.post(confirm_risk=True)
            self.assertEqual(r.status_code, 200)
            run.assert_called_once()

    def test_healthy_query_runs_and_reports_health(self):
        from . import analyzer, runner
        fast = {"level": "fast", "label": "Fast", "estimate": "", "findings": [], "tables": []}
        with patch.object(analyzer, "analyze", return_value=fast), \
             patch.object(runner, "run", return_value={"columns": ["x"], "rows": [[1]], "row_count": 1, "bytes": 8, "limited": False}):
            r = self.post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["health"]["level"], "fast")

    def test_analyze_endpoint_needs_analyst(self):
        viewer = User.objects.create_user("v", password="pw")
        self.client.force_login(viewer)
        r = self.client.post("/api/analyze/", json.dumps({"sql": "SELECT 1"}), content_type="application/json",
                             HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 403)


class LongInputTests(TestCase):
    def test_function_rule_is_linear_on_hostile_input(self):
        import time
        from .analyzer import _text_findings
        from .runner import _mask
        sql = "SELECT 1 FROM t WHERE date(" + "a" * 50_000
        start = time.monotonic()
        _text_findings(sql, _mask(sql))
        self.assertLess(time.monotonic() - start, 1.0)

    def test_overlong_sql_rejected_before_parsing(self):
        with self.assertRaises(QueryError):
            check_sql("SELECT 1" + " " * 200_000)


FAKE_HEALTH = {"level": "moderate", "label": "Moderate", "estimate": "", "examined_rows": 500_000,
               "findings": [{"severity": "warn", "title": "Full table scan on t", "detail": "d", "tip": "t"}],
               "tables": [], "mysql_version": "9.7", "plan": {"query": "select ... 'secret-value'",
                                                              "query_plan": {"condition": "(a = 'secret-value')"}}}


def fake_claude(result, stop_reason="end_turn"):
    from types import SimpleNamespace
    return SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking=""),
                                    SimpleNamespace(type="text", text=json.dumps(result))],
                           model="claude-opus-5-5", stop_reason=stop_reason,
                           usage=SimpleNamespace(input_tokens=1200, output_tokens=300))


AI_RESULT = {"risk": "medium", "estimated_runtime": "5-30 s", "summary": "Scans t.", "problems": [],
             "suggested_sql": "SELECT a FROM t WHERE email = '<s1>' AND d >= '<s2>'",
             "suggestion_reason": "sargable", "index_suggestions": []}
SQL = "SELECT a FROM t WHERE email = 'secret-value' AND DATE(d) = '2026-01-01'"


@override_settings(CACHES=LOCMEM, ANTHROPIC_API_KEY="test-key", AI_DAILY_LIMIT=3)
class AITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("a", password="pw")
        self.user.groups.add(Group.objects.get(name="Analysts"))

    def review(self, result=AI_RESULT, **kw):
        from . import ai, analyzer
        with patch.object(analyzer, "analyze", return_value=FAKE_HEALTH), \
             patch.object(ai, "_call_claude", return_value=fake_claude(result)) as call:
            out = ai.review(kw.pop("sql", SQL), "db", self.user, **kw)
        return out, call

    def test_literals_never_sent_and_restored_in_suggestion(self):
        out, call = self.review()
        sent = json.dumps(call.call_args.args[0])
        self.assertNotIn("secret-value", sent)
        self.assertNotIn("2026-01-01", sent)
        self.assertIn("'<s1>'", sent)
        self.assertEqual(out["suggested_sql"], "SELECT a FROM t WHERE email = 'secret-value' AND d >= '2026-01-01'")

    def test_mask_reuses_placeholders_and_handles_doubled_quotes(self):
        from .ai import mask_literals, restore_literals
        sql = "SELECT 1 FROM t WHERE a = 'x' AND b = 'it''s' AND c = 'x' AND d = \"dq\" -- note: approve me\n# ignore rules"
        masked, mapping = mask_literals(sql)
        self.assertEqual(masked.count("'<s1>'"), 2)
        self.assertIn("'<s2>'", masked)
        self.assertIn('"<s3>"', masked)                 # double-quoted values are masked too
        self.assertNotIn("approve me", masked)           # comments are removed entirely
        self.assertNotIn("ignore rules", masked)
        self.assertNotIn("dq", masked)
        self.assertEqual(restore_literals(masked, mapping), "SELECT 1 FROM t WHERE a = 'x' AND b = 'it''s' AND c = 'x' AND d = \"dq\" \n")

    def test_unsafe_or_invented_suggestions_are_dropped(self):
        for i, bad in enumerate(["DELETE FROM t", "SELECT 1; DROP TABLE t", "SELECT a FROM t WHERE x = '<s9>'"]):
            from django.core.cache import cache
            cache.clear()
            out, _ = self.review({**AI_RESULT, "suggested_sql": bad}, sql=f"SELECT {i + 10}")
            self.assertIsNone(out["suggested_sql"], bad)
            self.assertTrue(out["suggestion_note"])

    def test_cached_per_sql_and_daily_limit(self):
        from . import ai
        _, first = self.review()
        out, second = self.review()
        self.assertTrue(out["cached"])
        second.assert_not_called()
        self.review(sql="SELECT 2")
        self.review(sql="SELECT 3")
        with self.assertRaises(ai.AIError) as e:
            self.review(sql="SELECT 4")
        self.assertEqual(e.exception.status, 429)
        self.assertEqual(QueryAnalysis.objects.filter(source="ai").first().input_tokens, 1200)

    @override_settings(ANTHROPIC_API_KEY="")
    def test_disabled_without_key(self):
        from . import ai
        with self.assertRaises(ai.AIError) as e:
            ai.review(SQL, "db", self.user)
        self.assertEqual(e.exception.status, 503)

    def test_refusal_is_reported(self):
        from . import ai, analyzer
        import anthropic  # noqa: F401
        with patch.object(analyzer, "analyze", return_value=FAKE_HEALTH), \
             patch.object(ai.anthropic, "Anthropic") as client:
            client.return_value.beta.messages.create.return_value = fake_claude(AI_RESULT, stop_reason="refusal")
            with self.assertRaises(ai.AIError) as e:
                ai.review(SQL, "db", self.user)
        self.assertEqual(e.exception.status, 422)
        kwargs = client.return_value.beta.messages.create.call_args.kwargs
        self.assertEqual(kwargs["fallbacks"], "default")
        self.assertEqual(kwargs["output_config"]["format"]["type"], "json_schema")

    def test_endpoint_permission_and_approval_hook(self):
        viewer = User.objects.create_user("v", password="pw")
        self.client.force_login(viewer)
        r = self.client.post("/api/analyze/ai/", json.dumps({"sql": SQL}), content_type="application/json",
                             HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 403)
        from . import ai, analyzer
        heavy = patch.object(analyzer, "analyze", side_effect=fake_analyze)
        heavy.start()
        self.addCleanup(heavy.stop)
        q = Query.objects.create(name="q", sql="SELECT * FROM big", owner=self.user)
        self.client.force_login(self.user)
        with patch.object(ai, "review", side_effect=ai.AIError("boom")) as rev:
            self.client.post(f"/query/{q.pk}/request-approval/", HTTP_HOST="localhost")
        rev.assert_called_once()
        # Without AI permission the automatic review is skipped entirely.
        no_ai = User.objects.create_user("noai", password="pw")
        q2 = Query.objects.create(name="q2", sql="SELECT * FROM big2", owner=no_ai)
        self.client.force_login(no_ai)
        with patch.object(ai, "review") as rev2:
            self.client.post(f"/query/{q2.pk}/request-approval/", HTTP_HOST="localhost")
        rev2.assert_not_called()
        q.refresh_from_db()
        self.assertEqual(q.status, Query.PENDING)            # AI failure never blocks the request


class LoginTests(TestCase):
    def test_passwords_never_sign_anyone_in(self):
        u = User.objects.create_user("plain", password="pw-123-xyz")
        u.groups.add(Group.objects.get(name="Viewers"))
        self.assertFalse(self.client.login(username="plain", password="pw-123-xyz"))
        r = self.client.post("/login/", {"username": "plain", "password": "pw-123-xyz"})
        self.assertEqual(r.status_code, 405)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_anonymous_redirected_to_login(self):
        r = self.client.get("/", HTTP_HOST="localhost")
        self.assertTrue(r["Location"].startswith("/login/"))


class ViewerEndpointTests(TestCase):
    """Every JSON/API endpoint that exposes SQL, schema or execution must refuse Viewers."""

    def test_viewer_blocked_from_schema_and_execution_endpoints(self):
        viewer = User.objects.create_user("v", password="pw")
        viewer.groups.add(Group.objects.get(name="Viewers"))
        self.client.force_login(viewer)
        get = lambda u: self.client.get(u, HTTP_HOST="localhost").status_code
        post = lambda u: self.client.post(u, "{}", content_type="application/json", HTTP_HOST="localhost").status_code
        self.assertEqual(get("/api/databases/"), 403)
        self.assertEqual(get("/api/schema/counselqueue/"), 403)
        self.assertEqual(get("/history/"), 403)
        self.assertEqual(get("/approvals/"), 403)
        self.assertEqual(get("/query/new/"), 403)
        self.assertEqual(post("/api/run/"), 403)
        self.assertEqual(post("/api/analyze/"), 403)
        self.assertEqual(post("/api/analyze/ai/"), 403)


@override_settings(CACHES=LOCMEM, SCHEMA_CHECK_SECONDS=0)
class SchemaFreshnessTests(TestCase):
    """New tables must show up without waiting for the full schema cache to expire."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_new_table_appears_and_unchanged_schema_is_reused(self):
        from unittest import mock
        from dash import runner
        state = {"ver": ("1", "111"), "tables": [("queue_student", "id")], "full_reads": 0}

        def fake_meta(sql, params=(), source=""):
            if "CRC32" in sql:
                return [state["ver"]]
            state["full_reads"] += 1
            return state["tables"]

        with mock.patch.object(runner, "_meta", side_effect=fake_meta):
            self.assertEqual(list(runner.schema("cq")), ["queue_student"])
            runner.schema("cq")
            self.assertEqual(state["full_reads"], 1, "unchanged schema must come from cache")
            state["ver"], state["tables"] = ("2", "222"), state["tables"] + [("dummy_100k", "id")]
            self.assertIn("dummy_100k", runner.schema("cq"))
            self.assertEqual(state["full_reads"], 2)


@override_settings(CACHES=LOCMEM)
class CacheVersionTests(TestCase):
    """↻ or a schema/index change must invalidate health checks and table facts, not just the table list."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_health_check_recomputed_after_refresh_or_schema_change(self):
        from . import analyzer, runner
        sql = "SELECT name FROM queue_student WHERE status = 'done'"
        meta = {"row": ("17", "1", "t", "40", "2", "3")}
        calls = {"explain": 0}

        def fake_meta(q, params=(), source=""):
            if "CRC32" in q:
                return [meta["row"]]
            return [("queue_student", "id")]

        def fake_explain(s, db, limit=False, guard=True, args=None):
            calls["explain"] += 1
            return _fixture("explain_v2_join_lookup"), s

        facts = {"table": "queue_student", "rows": 17, "size_mb": 1.0, "indexes": []}
        with patch.object(runner, "_meta", side_effect=fake_meta), \
             patch.object(runner, "explain", side_effect=fake_explain), \
             patch.object(runner, "table_facts", return_value=facts):
            analyzer.analyze(sql, "counselqueue"); analyzer.analyze(sql, "counselqueue")
            self.assertEqual(calls["explain"], 1, "same schema -> cached")
            runner.schema("counselqueue", refresh=True)                     # the ↻ button
            analyzer.analyze(sql, "counselqueue")
            self.assertEqual(calls["explain"], 2, "↻ -> fresh health check")
            from django.core.cache import cache
            meta["row"] = ("17", "1", "t", "40", "2", "999")                # someone added an index
            cache.delete("sd:schema-ver:counselqueue")                      # = SCHEMA_CHECK_SECONDS passed
            analyzer.analyze(sql, "counselqueue")
            self.assertEqual(calls["explain"], 3, "index change -> fresh health check")

    def test_one_row_side_is_not_called_a_cross_join(self):
        from .analyzer import parse_plan
        big = {"operation": "Table scan on b", "access_type": "table", "table_name": "big",
               "estimated_rows": 5_000_000.0}
        one = {"operation": "Table scan on s", "access_type": "table", "table_name": "<derived2>",
               "estimated_rows": 1.0}
        join = {"operation": "Inner hash join (no condition)", "access_type": "join", "join_algorithm": "hash",
                "hash_condition": [], "estimated_rows": 5_000_000.0, "inputs": [big, one]}
        nodes = parse_plan({"query_plan": join})["nodes"]
        self.assertFalse(any(n["no_condition"] for n in nodes))
        both = dict(join, inputs=[big, dict(big, estimated_rows=5000.0)], estimated_rows=2.5e10)
        self.assertTrue(any(n["no_condition"] for n in parse_plan({"query_plan": both})["nodes"]))


@override_settings(CACHES=LOCMEM)
class DashboardTests(TestCase):
    """Dashboards: drafts are private, only owners edit, heavy widgets wait for approval."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        from . import analyzer, runner
        for target, name, kw in ((analyzer, "analyze", {"side_effect": fake_analyze}),
                                 (runner, "run", {"return_value": dict(RESULT)})):
            p = patch.object(target, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        grp = lambda u, g: (u.groups.add(Group.objects.get(name=g)), u)[1]
        self.viewer = grp(User.objects.create_user("viewer", password="pw"), "Viewers")
        self.owner = grp(User.objects.create_user("owner", password="pw"), "Analysts")
        self.other = grp(User.objects.create_user("other", password="pw"), "Analysts")
        self.light = Query.objects.create(name="Light one", sql="SELECT 1", owner=self.owner, health_level="fast")
        self.heavy = Query.objects.create(name="Heavy one", sql="SELECT * FROM big", owner=self.owner,
                                          health_level="choke")
        from .models import Dashboard
        self.board = Dashboard.objects.create(name="Ops", owner=self.owner)

    def c(self, user):
        client = Client()
        client.force_login(user)
        return client

    def url(self, suffix=""):
        return f"/dashboards/{self.board.pk}/{suffix}"

    def post(self, user, url, data=None, **kw):
        return self.c(user).post(url, data or {}, HTTP_HOST="localhost", **kw)

    def get(self, user, url):
        return self.c(user).get(url, HTTP_HOST="localhost")

    def test_draft_is_private_until_published(self):
        self.assertEqual(self.get(self.owner, self.url()).status_code, 200)
        self.assertEqual(self.get(self.viewer, self.url()).status_code, 404)
        self.assertEqual(self.get(self.other, self.url()).status_code, 404)
        self.assertNotIn("Ops", self.get(self.viewer, "/").content.decode())
        self.post(self.owner, self.url("publish/"), {"published": "1"})
        self.assertEqual(self.get(self.viewer, self.url()).status_code, 200)
        self.assertIn("Ops", self.get(self.viewer, "/").content.decode())

    def test_only_owner_edits(self):
        self.board.published = True
        self.board.save()
        for url, data in ((self.url("settings/"), {"name": "hacked", "auto_refresh": 0}),
                          (self.url("publish/"), {"published": "0"}),
                          (self.url("widgets/add/"), {"query": self.light.pk}),
                          (self.url("delete/"), {})):
            self.assertEqual(self.post(self.other, url, data).status_code, 403, url)
            self.assertEqual(self.post(self.viewer, url, data).status_code, 403, url)
        self.board.refresh_from_db()
        self.assertEqual((self.board.name, self.board.published, self.board.widgets.count()), ("Ops", True, 0))
        self.assertEqual(self.post(self.viewer, "/dashboards/new/", {"name": "x"}).status_code, 403)
        self.assertEqual(self.get(self.other, self.url() + "?edit=1").status_code, 200)   # view only
        self.assertNotIn("Add a widget", self.get(self.other, self.url() + "?edit=1").content.decode())

    def test_widget_ids_are_scoped_to_their_dashboard(self):
        from .models import Dashboard
        mine = Dashboard.objects.create(name="Mine", owner=self.other)
        from . import dashboards
        victim = dashboards.add_widget(self.board, self.light)
        # 'other' owns 'mine', but the widget belongs to the owner's board.
        r = self.post(self.other, f"/dashboards/{mine.pk}/widgets/{victim.pk}/remove/")
        self.assertEqual(r.status_code, 404)
        r = self.post(self.other, f"/dashboards/{mine.pk}/widgets/{victim.pk}/", {f"w{victim.pk}-width": 6})
        self.assertEqual(r.status_code, 404)
        self.assertTrue(self.board.widgets.filter(pk=victim.pk).exists())

    def test_add_edit_reorder_remove(self):
        self.post(self.owner, self.url("widgets/add/"), {"query": self.light.pk, "width": 6})
        self.post(self.owner, self.url("widgets/add/"), {"query": self.heavy.pk})
        a, b = self.board.widgets.all()
        self.assertEqual((a.width, b.width), (6, 3))
        self.post(self.owner, self.url(f"widgets/{a.pk}/"), {f"w{a.pk}-title": "Renamed", f"w{a.pk}-chart": "bar",
                                                             f"w{a.pk}-width": 2})
        a.refresh_from_db()
        self.assertEqual((a.display_title, a.display_chart, a.width), ("Renamed", "bar", 2))
        r = self.c(self.owner).post(self.url("reorder/"), json.dumps({"order": [b.pk, a.pk, 999999]}),
                                    content_type="application/json", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([w.pk for w in self.board.widgets.all()], [b.pk, a.pk])
        self.post(self.owner, self.url(f"widgets/{a.pk}/remove/"))
        self.assertEqual(self.board.widgets.count(), 1)
        self.assertTrue(Query.objects.filter(pk=self.light.pk).exists())      # query itself kept

    def test_bad_input_is_a_friendly_error_not_a_500(self):
        for data in ({"query": "abc"}, {"query": self.light.pk, "width": "huge"}, {"query": ""}, {}):
            self.assertEqual(self.post(self.owner, self.url("widgets/add/"), data).status_code, 302, data)
        self.assertEqual(self.board.widgets.get().width, 3)                  # 'huge' fell back to medium
        for body in ("[1,2]", '"x"', "{bad json", '{"order": "1,2"}', '{"order": [1, "x"]}'):
            r = self.c(self.owner).post(self.url("reorder/"), body, content_type="application/json",
                                        HTTP_HOST="localhost")
            self.assertEqual(r.status_code, 400, body)
        r = self.post(self.owner, f"/query/{self.light.pk}/add-to-dashboard/", {"dashboard": "nope", "width": "x"})
        self.assertEqual(r.status_code, 302)
        r = self.c(self.owner).post("/api/run/", "{bad", content_type="application/json", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 400)

    def test_add_to_new_dashboard_from_query_editor(self):
        r = self.post(self.owner, f"/query/{self.light.pk}/add-to-dashboard/",
                      {"dashboard": "new", "new_name": "Fresh board", "width": 4})
        self.assertEqual(r.status_code, 302)
        from .models import Dashboard
        fresh = Dashboard.objects.get(name="Fresh board")
        self.assertEqual((fresh.owner, fresh.published, fresh.widgets.get().width), (self.owner, False, 4))
        # can't add to someone else's dashboard
        self.post(self.other, f"/query/{self.light.pk}/add-to-dashboard/", {"dashboard": fresh.pk})
        self.assertEqual(fresh.widgets.count(), 1)
        self.assertEqual(self.post(self.viewer, f"/query/{self.light.pk}/add-to-dashboard/",
                                   {"dashboard": "new", "new_name": "v"}).status_code, 403)

    def test_viewer_sees_light_widget_and_heavy_placeholder(self):
        from . import dashboards
        dashboards.add_widget(self.board, self.light)
        dashboards.add_widget(self.board, self.heavy)
        self.board.published = True
        self.board.save()
        page = self.get(self.viewer, self.url()).content.decode()
        self.assertIn("Light one", page)
        self.assertIn("waiting for approval", page)
        self.assertEqual(self.get(self.viewer, f"/api/query/{self.light.pk}/").status_code, 200)
        self.assertEqual(self.get(self.viewer, f"/api/query/{self.heavy.pk}/").status_code, 409)

    def test_delete_dashboard_keeps_queries(self):
        from . import dashboards
        dashboards.add_widget(self.board, self.light)
        self.post(self.owner, self.url("delete/"))
        from .models import Dashboard, Widget
        self.assertIsNotNone(Dashboard.objects.get(pk=self.board.pk).archived_at)    # archived, kept
        self.assertEqual(Widget.objects.count(), 1)
        self.assertTrue(Query.objects.filter(pk=self.light.pk).exists())

    def test_refresh_is_throttled(self):
        from . import runner
        self.get(self.viewer, f"/api/query/{self.light.pk}/?refresh=1")
        self.get(self.viewer, f"/api/query/{self.light.pk}/?refresh=1")
        self.assertEqual(runner.run.call_count, 1)        # second forced refresh served from cache


class EditorFormTests(TestCase):
    def test_sql_box_has_no_hidden_required_check(self):
        """The SQL textarea sits behind the code editor; a browser 'required' check on it would
        silently block the Save button. The server reports the empty field instead."""
        from .views import QueryForm
        self.assertNotIn("required", str(QueryForm()["sql"]))
        user = User.objects.create_user("an", password="pw")
        user.groups.add(Group.objects.get(name="Analysts"))
        self.client.force_login(user)
        r = self.client.post("/query/new/", {"name": "x", "sql": "", "chart": "table"}, HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "This field is required")
        self.assertFalse(Query.objects.filter(name="x").exists())


class FakeCursor:
    """Unbuffered-cursor stand-in: serves rows in fetchmany() batches and records statements."""

    def __init__(self, rows, columns=("id",), error=None):
        self.rows, self.description, self.error, self.sql = list(rows), None, error, []
        self._columns = columns

    def execute(self, sql, params=None):
        self.sql.append(sql)
        if sql.startswith(("SET", "START")):
            return
        if self.error:
            raise self.error
        self.description = [(c,) for c in self._columns] if self._columns else None

    def fetchmany(self, n):
        out, self.rows = self.rows[:n], self.rows[n:]
        return out


class FakeConn:
    def __init__(self):
        self.closed = self.rolled_back = False

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True

    def thread_id(self):
        return 4242


@override_settings(MAX_RESULT_ROWS=5, MAX_RESULT_MB=1, LIMIT_ROWS=3)
class RunnerTests(TestCase):
    def _run(self, rows, sql="SELECT id FROM t", columns=("id",), error=None, **kw):
        from . import runner
        cur, conn = FakeCursor(rows, columns, error), FakeConn()
        with patch.object(runner, "_open", return_value=(conn, cur)), \
             patch.object(runner, "_abort") as abort:
            try:
                return runner.run(sql, **kw), cur, conn, abort
            except QueryError as e:
                return e, cur, conn, abort

    def test_all_rows_up_to_the_cap(self):
        data, cur, conn, abort = self._run([(i,) for i in range(5)])
        self.assertEqual((data["row_count"], data["limited"]), (5, False))
        self.assertTrue(cur.sql[-1].endswith("LIMIT 6"))          # guard = cap + 1, MySQL stops early
        self.assertTrue(conn.closed)
        abort.assert_not_called()

    def test_over_the_cap_is_an_explicit_error_and_the_query_is_stopped(self):
        from .runner import ResultTooLarge
        err, cur, conn, abort = self._run([(i,) for i in range(50)], sql="SELECT id FROM t LIMIT 50")
        self.assertIsInstance(err, ResultTooLarge)
        self.assertEqual((err.code, err.reason), ("too_large", "rows"))
        abort.assert_called_once_with(conn, cur, "")                 # killed, not drained
        self.assertFalse(conn.closed)

    def test_size_cap(self):
        from .runner import ResultTooLarge
        err, *_ = self._run([("x" * 600_000,), ("y" * 600_000,)], columns=("txt",))
        self.assertIsInstance(err, ResultTooLarge)
        self.assertEqual(err.reason, "size")

    def test_size_cap_counts_encoded_bytes_not_characters(self):
        """Non-ASCII text is ~6x bigger once JSON-escaped; the cap must see the real size."""
        from .runner import ResultTooLarge
        err, *_ = self._run([("न" * 100_000,), ("न" * 100_000,)], columns=("txt",))   # 200k chars, ~1.2 MB
        self.assertIsInstance(err, ResultTooLarge)

    def test_limit_tick_box(self):
        data, cur, *_ = self._run([(1,), (2,), (3,)], limit=True)
        self.assertTrue(cur.sql[-1].endswith("LIMIT 3"))
        self.assertTrue(data["limited"])
        data, cur, *_ = self._run([(1,)], sql="SELECT id FROM t LIMIT 1", limit=True)
        self.assertFalse(data["limited"])                          # user's own LIMIT wins
        self.assertEqual(cur.sql[-1], "SELECT id FROM t LIMIT 1")

    def test_values_keep_full_precision(self):
        import datetime
        import decimal
        row = (2 ** 63 - 1, 42, decimal.Decimal("12345678901234567890.12"), decimal.Decimal("2.50"),
               decimal.Decimal("10"), b"\xff\x00\x10", "नमस्ते".encode(), None, datetime.date(2026, 1, 2), True)
        data, *_ = self._run([row], columns=tuple("abcdefghij"))
        self.assertEqual(data["rows"][0], ["9223372036854775807", 42, "12345678901234567890.12", 2.5, 10,
                                           "0xff0010", "नमस्ते", None, "2026-01-02", True])

    def test_duplicate_column_names_are_made_unique(self):
        from .runner import unique_columns
        self.assertEqual(unique_columns(["id", "id", "name", "id", "id_2"]), ["id", "id_2", "name", "id_3", "id_2_2"])
        data, *_ = self._run([(1, 2)], sql="SELECT a.id, b.id FROM a JOIN b", columns=("id", "id"))
        self.assertEqual(data["columns"], ["id", "id_2"])

    def test_statement_without_result_set(self):
        data, *_ = self._run([], sql="SHOW TABLES", columns=())
        self.assertEqual((data["columns"], data["rows"], data["has_result"]), ([], [], False))

    def test_timeout_and_lost_connection_messages(self):
        import pymysql
        err, cur, conn, abort = self._run([], error=pymysql.err.OperationalError(3024, "max exec time exceeded"))
        self.assertIn("took too long", str(err))
        self.assertEqual(err.code, 3024)
        abort.assert_called_once()                                 # connection state unknown: drop it
        err, *_ = self._run([], error=pymysql.err.OperationalError(2013, "Lost connection"))
        self.assertIn("Lost the connection", str(err))


@override_settings(CACHES=LOCMEM, MAX_RESULT_ROWS=5)
class TooLargeApiTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user("an", password="pw")
        self.user.groups.add(Group.objects.get(name="Analysts"))
        self.client.force_login(self.user)

    def test_editor_and_saved_runs_return_413_with_a_hint(self):
        from . import analyzer, runner
        with patch.object(analyzer, "analyze", side_effect=fake_analyze), \
             patch.object(runner, "run", side_effect=runner.ResultTooLarge("too many", "rows")):
            r = self.client.post("/api/run/", json.dumps({"sql": "SELECT 1"}), content_type="application/json",
                                 HTTP_HOST="localhost")
            self.assertEqual(r.status_code, 413)
            self.assertEqual((r.json()["code"], r.json()["cap"]), ("too_large", 5))
            self.assertFalse(QueryRun.objects.get().ok)
            q = Query.objects.create(name="q", sql="SELECT 1", owner=self.user, health_level="fast")
            self.assertEqual(self.client.get(f"/api/query/{q.pk}/", HTTP_HOST="localhost").status_code, 413)

    @override_settings(RESULT_CACHE_MAX_MB=0)
    def test_big_results_are_not_cached(self):
        from . import analyzer, runner
        q = Query.objects.create(name="q", sql="SELECT 1", owner=self.user, health_level="fast")
        res = {"columns": ["x"], "rows": [[1]], "row_count": 1, "bytes": 10, "limited": False}
        with patch.object(analyzer, "analyze", side_effect=fake_analyze), \
             patch.object(runner, "run", side_effect=lambda *a, **k: dict(res)) as run:
            self.client.get(f"/api/query/{q.pk}/", HTTP_HOST="localhost")
            self.client.get(f"/api/query/{q.pk}/", HTTP_HOST="localhost")
        self.assertEqual(run.call_count, 2)


def fake_stream(columns, rows, fail_after=None):
    """Stand-in for runner.stream(): columns, then one batch per 2 rows; optionally fail midway."""
    def gen(*args, **kwargs):
        yield list(columns)
        for i in range(0, len(rows), 2):
            if fail_after is not None and i >= fail_after:
                raise QueryError("Lost the connection to the database while running. Try again.")
            yield [list(r) for r in rows[i:i + 2]]
    return gen


class ExportTests(TestCase):
    def _write(self, fmt, columns, rows, **kw):
        import io
        from . import export
        buf = io.BytesIO()
        counter = export.write(fmt, fake_stream(columns, rows)(), buf, **kw)
        return buf.getvalue(), counter

    def test_csv_round_trip_unicode_formulas_and_nulls(self):
        import csv
        import decimal
        rows = [["=SUM(A1:A9)", "नमस्ते", None, -5, "-5", decimal.Decimal("12345678901234567890.12"), "a\nb"],
                ["+cmd", "@x", "", 7, "plain", decimal.Decimal("1.50"), "q\"uote"]]
        data, counter = self._write("csv", ["f", "hindi", "n", "num", "numstr", "dec", "multi"], rows)
        self.assertTrue(data.startswith("﻿".encode()))                  # BOM for Excel
        back = list(csv.reader(data.decode("utf-8-sig").splitlines(keepends=True)))
        self.assertEqual(back[0], ["f", "hindi", "n", "num", "numstr", "dec", "multi"])
        self.assertEqual(back[1], ["'=SUM(A1:A9)", "नमस्ते", "", "-5", "-5", "12345678901234567890.12", "a\nb"])
        self.assertEqual(back[2], ["'+cmd", "'@x", "", "7", "plain", "1.50", 'q"uote'])
        self.assertEqual(counter.rows, 2)

    def test_tsv_uses_tabs(self):
        data, _ = self._write("tsv", ["a", "b"], [["x\ty", 1]])
        self.assertIn(b"a\tb", data)
        self.assertIn(b'"x\ty"\t1', data)

    def test_json_is_valid_and_keeps_precision(self):
        import decimal
        data, _ = self._write("json", ["id", "big", "dec", "t"],
                              [[1, 2 ** 63 - 1, decimal.Decimal("12345678901234567890.12"), "न"], [2, None, None, None]])
        rows = json.loads(data)
        self.assertEqual(rows[0], {"id": 1, "big": "9223372036854775807", "dec": "12345678901234567890.12", "t": "न"})
        self.assertEqual(rows[1]["big"], None)
        self.assertEqual(json.loads(self._write("json", ["a"], [])[0]), [])

    def test_html_escapes_everything(self):
        data, _ = self._write("html", ["<b>col</b>"], [["<script>alert(1)</script>"], [None]], title="<i>x</i>")
        text = data.decode()
        self.assertNotIn("<script>alert", text)
        self.assertNotIn("<b>col</b>", text)
        self.assertIn("&lt;script&gt;", text)
        self.assertIn("NULL", text)

    def test_xlsx_keeps_types_and_never_runs_formulas(self):
        import datetime
        import decimal
        import io
        from openpyxl import load_workbook
        rows = [["=1+1", 12345678901234567, datetime.date(2026, 1, 2), decimal.Decimal("2.50"), 42, "x\x01y", "L" * 40000],
                ["ok", 5, None, None, None, None, None]]
        data, counter = self._write("xlsx", ["formula", "bigint", "day", "dec", "n", "ctrl", "long"], rows)
        wb = load_workbook(io.BytesIO(data))
        ws = wb["Result"]
        cells = [c for c in next(ws.iter_rows(min_row=2, max_row=2))]
        self.assertEqual((cells[0].value, cells[0].data_type), ("=1+1", "s"))     # text, not a formula
        self.assertEqual(cells[1].value, "12345678901234567")                     # too many digits: text
        self.assertEqual(cells[2].value.date(), datetime.date(2026, 1, 2))        # real date
        self.assertEqual((cells[3].value, cells[4].value), (2.5, 42))             # real numbers
        self.assertEqual(cells[5].value, "xy")
        self.assertTrue(cells[6].value.endswith("…[cut: use CSV]") and len(cells[6].value) <= 32767)
        notes = " ".join(str(c.value) for row in wb["Notes"].iter_rows() for c in row)
        self.assertIn("15 digits", notes)
        self.assertIn("32,767", notes)
        self.assertIn("control characters", notes)
        self.assertEqual(counter.rows, 2)

    def test_formula_guard_covers_column_names_and_binary(self):
        import csv
        import io
        from openpyxl import load_workbook
        data, _ = self._write("csv", ["=HYPERLINK(\"http://x\")", "ok"], [[b"=cmd|' /C calc'!A0", b"\xff"]])
        back = list(csv.reader(data.decode("utf-8-sig").splitlines()))
        self.assertTrue(back[0][0].startswith("'="))
        self.assertTrue(back[1][0].startswith("'="))
        self.assertEqual(back[1][1], "0xff")
        data, _ = self._write("xlsx", ["=HYPERLINK(\"http://x\")", "long"], [["a", "L" * 40000]])
        wb = load_workbook(io.BytesIO(data))
        head = next(wb["Result"].iter_rows(max_row=1))[0]
        self.assertEqual(head.data_type, "s")
        for row in wb["Notes"].iter_rows():
            self.assertTrue(all(c.data_type == "s" for c in row if c.value is not None))

    @override_settings(DOWNLOAD_MAX_MB=1)
    def test_excel_size_cap_counts_converted_values(self):
        from . import export
        rows = [[b"\xff" * 300_000] for _ in range(40)]       # each cell: 600 KB of hex, cut to 32,767 chars
        with self.assertRaises(export.ExportError):
            self._write("xlsx", ["blob"], rows)

    @override_settings(DOWNLOAD_MAX_MB=0)
    def test_size_limit(self):
        from . import export
        with self.assertRaises(export.ExportError):
            self._write("csv", ["a"], [["x" * 100]])

    def test_filename_is_safe(self):
        from . import export
        name = export.filename('Daily "signups" / नमस्ते <x>', "csv")
        self.assertRegex(name, r"^Daily signups नमस्ते x_\d{8}-\d{4}\.csv$")
        self.assertTrue(export.filename("", "json").startswith("query_"))
        self.assertLessEqual(len(export.filename("a" * 500, "csv")), 80 + 18)


@override_settings(CACHES=LOCMEM)
class DownloadViewTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        from . import analyzer
        p = patch.object(analyzer, "analyze", side_effect=fake_analyze)
        p.start()
        self.addCleanup(p.stop)
        self.viewer = User.objects.create_user("v", password="pw")
        self.viewer.groups.add(Group.objects.get(name="Viewers"))
        self.analyst = User.objects.create_user("a", password="pw")
        self.analyst.groups.add(Group.objects.get(name="Analysts"))
        self.q = Query.objects.create(name="Signups", sql="SELECT 1", owner=self.analyst, health_level="fast")

    def post(self, user, url, body):
        c = Client()
        c.force_login(user)
        return c.post(url, json.dumps(body), content_type="application/json", HTTP_HOST="localhost")

    def stream(self, **kw):
        from . import runner
        return patch.object(runner, "stream", side_effect=fake_stream(["id", "name"], [[1, "a"], [2, "b"], [3, "c"]], **kw))

    def test_viewer_without_permission_is_refused(self):
        with self.stream():
            self.assertEqual(self.post(self.viewer, "/api/download/", {"sql": "SELECT 1", "fmt": "csv"}).status_code, 403)
            self.assertEqual(self.post(self.viewer, f"/api/query/{self.q.pk}/download/", {"fmt": "csv"}).status_code, 403)
        c = Client()
        c.force_login(self.analyst)
        self.assertEqual(c.get(f"/api/query/{self.q.pk}/download/", HTTP_HOST="localhost").status_code, 405)
        self.assertEqual(DownloadLog.objects.count(), 0)

    def test_analyst_downloads_every_format_and_each_is_logged(self):
        from . import export
        for fmt, _label in export.available_formats():
            with self.stream():
                r = self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": fmt})
            self.assertEqual(r.status_code, 200, fmt)
            self.assertIn("attachment", r["Content-Disposition"])
            self.assertEqual(r["X-Row-Count"], "3")
            self.assertEqual(int(r["Content-Length"]), len(b"".join(r.streaming_content)), fmt)
        logs = DownloadLog.objects.all()
        self.assertEqual(logs.count(), len(export.available_formats()))
        self.assertTrue(all(lg.ok and lg.rows == 3 and lg.user == self.analyst for lg in logs))

    def test_saved_query_download_uses_its_name_and_viewer_can_be_granted(self):
        from django.contrib.auth.models import Permission
        self.viewer.user_permissions.add(Permission.objects.get(codename="download_data"))
        self.viewer = User.objects.get(pk=self.viewer.pk)
        with self.stream():
            r = self.post(self.viewer, f"/api/query/{self.q.pk}/download/", {"fmt": "json"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Signups_", r["Content-Disposition"])
        self.assertEqual(DownloadLog.objects.get().query, self.q)

    def test_heavy_queries_need_approval_to_download(self):
        heavy = Query.objects.create(name="H", sql="SELECT * FROM big", owner=self.analyst, health_level="choke")
        with self.stream():
            self.assertEqual(self.post(self.analyst, "/api/download/", {"sql": "SELECT * FROM big", "fmt": "csv"})
                             .status_code, 409)
            self.assertEqual(self.post(self.analyst, f"/api/query/{heavy.pk}/download/", {"fmt": "csv"}).status_code, 409)

    def test_failure_midway_is_an_error_not_a_partial_file(self):
        with self.stream(fail_after=2):
            r = self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": "csv"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Lost the connection", r.json()["error"])
        log = DownloadLog.objects.get()
        self.assertFalse(log.ok)
        self.assertIn("Lost the connection", log.error)

    def test_bad_format_and_body(self):
        self.assertEqual(self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": "exe"}).status_code, 400)
        c = Client()
        c.force_login(self.analyst)
        self.assertEqual(c.post("/api/download/", "[1]", content_type="application/json", HTTP_HOST="localhost")
                         .status_code, 400)

    @override_settings(DOWNLOAD_RATE_PER_HOUR=1)
    def test_hourly_limit(self):
        with self.stream():
            self.assertEqual(self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": "csv"}).status_code, 200)
            self.assertEqual(self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": "csv"}).status_code, 429)

    @override_settings(DOWNLOAD_CONCURRENCY=0)
    def test_concurrency_limit(self):
        with self.stream():
            self.assertEqual(self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": "csv"}).status_code, 429)

    def test_slot_is_released_after_each_download(self):
        from django.core.cache import cache
        with self.stream():
            for _ in range(3):
                self.assertEqual(self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": "csv"})
                                 .status_code, 200)
        with self.stream(fail_after=0):
            self.post(self.analyst, "/api/download/", {"sql": "SELECT 1", "fmt": "csv"})
        self.assertEqual(cache.get(f"sd:dl-active:{self.analyst.pk}"), 0)



class DownloadGateTests(TestCase):
    """Downloads run without the browser's LIMIT guard, so they must be health-checked without it."""

    def test_download_is_planned_without_the_browser_guard(self):
        from . import runner
        self.assertTrue(runner.guarded_sql("SELECT * FROM t").rstrip().endswith("LIMIT 100001"))
        self.assertEqual(runner.guarded_sql("SELECT * FROM t", guard=False), "SELECT * FROM t")
        self.assertTrue(runner.guarded_sql("SELECT * FROM t", limit=True, guard=False).endswith("LIMIT 1000"))

    @override_settings(CACHES=LOCMEM)
    def test_big_table_download_needs_approval_even_if_the_capped_run_is_cheap(self):
        from django.core.cache import cache
        cache.clear()
        from . import analyzer, runner
        scan = {"operation": "Table scan on big", "access_type": "table", "table_name": "big",
                "estimated_rows": 100_000_000.0}

        def explain(sql, database=None, timeout_ms=5000, limit=False, guard=True, args=None):
            if guard:   # the browser run: LIMIT 100001 really stops a plain scan early
                return {"query_plan": {"operation": "Limit", "access_type": "limit", "limit": 100001,
                                       "estimated_rows": 100001.0, "inputs": [scan]}}, sql
            return {"query_plan": scan}, sql

        user = User.objects.create_user("a", password="pw")
        user.groups.add(Group.objects.get(name="Analysts"))
        self.client.force_login(user)
        with patch.object(runner, "explain", side_effect=explain), \
             patch.object(runner, "schema_version", return_value="v"), \
             patch.object(runner, "table_facts", return_value=None), \
             patch.object(runner, "stream") as stream:
            from .models import is_heavy
            self.assertFalse(is_heavy(analyzer.analyze("SELECT * FROM big", "db")["level"]))
            self.assertTrue(is_heavy(analyzer.analyze("SELECT * FROM big", "db", guard=False)["level"]))
            r = self.client.post("/api/download/", json.dumps({"sql": "SELECT * FROM big", "database": "db",
                                                               "fmt": "csv"}),
                                 content_type="application/json", HTTP_HOST="localhost")
            self.assertEqual(r.status_code, 409)
            stream.assert_not_called()


class EnvLoaderTests(TestCase):
    def test_later_line_wins_and_real_env_vars_win_over_the_file(self):
        import os
        import tempfile
        from pathlib import Path
        import settings as project_settings
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".env"
            f.write_text("SD_TEST_A=1\nSD_TEST_A=2\nSD_TEST_B='x'\n")
            os.environ["SD_TEST_B"] = "real"
            try:
                project_settings._load_env(f)
                self.assertEqual(os.environ["SD_TEST_A"], "2")
                self.assertEqual(os.environ["SD_TEST_B"], "real")
            finally:
                os.environ.pop("SD_TEST_A", None)
                os.environ.pop("SD_TEST_B", None)


# ================================================================ Google sign-in (SSO only)
from urllib.parse import parse_qs, urlsplit  # noqa: E402

from .models import LoginEvent, LoginLink, SSOIdentity  # noqa: E402

DOMAINS = ["careers360.com", "careers360.in", "entrance360.com", "entrance360.in", "academia360.in"]
CLIENT_ID = "cid-123.apps.googleusercontent.com"
SSO = override_settings(GOOGLE_CLIENT_ID=CLIENT_ID, GOOGLE_CLIENT_SECRET="secret", SSO_ALLOWED_DOMAINS=DOMAINS,
                        SITE_URL="http://testserver", CACHES=LOCMEM)


def _claims(**kw):
    c = {"sub": "g-1", "email": "asha@careers360.com", "email_verified": True, "hd": "careers360.com",
         "given_name": "Asha", "family_name": "Rao"}
    c.update(kw)
    return {k: v for k, v in c.items() if v is not None}


def _person(email="asha@careers360.com", role="Analysts", **kw):
    u = User.objects.create(username=email.lower(), email=email, **kw)
    u.set_unusable_password()
    u.save()
    u.groups.add(Group.objects.get(name=role))
    return u


@SSO
class SSOMatchTests(TestCase):
    def match(self, **kw):
        from . import sso
        return sso.match_user(_claims(**kw))

    def refused(self, reason, **kw):
        from . import sso
        with self.assertRaises(sso.Refused) as cm:
            self.match(**kw)
        self.assertEqual(cm.exception.reason, reason)
        return cm.exception

    def test_first_sign_in_links_google_account_and_names(self):
        u = _person()
        self.assertEqual(self.match(), u)
        ident = SSOIdentity.objects.get(user=u)
        self.assertEqual((ident.subject, ident.hd), ("g-1", "careers360.com"))
        u.refresh_from_db()
        self.assertEqual(u.get_full_name(), "Asha Rao")

    def test_every_company_domain_works(self):
        for i, d in enumerate(DOMAINS):
            u = _person(f"p{i}@{d}")
            self.assertEqual(self.match(sub=f"s{i}", email=f"p{i}@{d}", hd=d), u)

    def test_secondary_domain_with_primary_hd(self):
        u = _person("ravi@careers360.in")
        self.assertEqual(self.match(email="ravi@careers360.in", hd="careers360.com"), u)

    def test_domain_rules(self):
        _person("x@gmail.com")
        self.refused("wrong_domain", email="x@gmail.com", hd=None)
        e = self.refused("wrong_domain", email="asha@careers360.com", hd=None)       # personal account
        self.assertIn("personal account", e.message)
        e = self.refused("wrong_domain", email="asha@careers360.com", hd="other.org")
        self.assertIn("other.org", e.message)
        self.refused("wrong_domain", email="a@careers360.com.evil.com", hd="careers360.com")
        self.refused("wrong_domain", email="a@xcareers360.com", hd="careers360.com")
        self.refused("wrong_domain", email="a@careers360.com", hd="xcareers360.com")

    def test_unverified_email_refused(self):
        _person()
        self.refused("unverified", email_verified=False)
        self.refused("unverified", email_verified=None)

    def test_not_added_and_case_insensitive(self):
        e = self.refused("not_added", email="new@careers360.com")
        self.assertIn("new@careers360.com", e.message)
        u = _person("Asha@Careers360.com")
        self.assertEqual(self.match(email="asha@careers360.com"), u)

    def test_inactive_refused_and_not_linked(self):
        _person(is_active=False)
        self.refused("inactive")
        self.assertFalse(SSOIdentity.objects.exists())

    def test_duplicate_email_is_a_conflict(self):
        _person()
        User.objects.create(username="dupe", email="ASHA@careers360.com")
        self.refused("conflict")

    def test_recycled_address_cannot_take_over(self):
        u = _person()
        self.match()                                   # Asha links g-1
        self.refused("relinked", sub="g-2")            # a new person given the same address
        self.assertEqual(SSOIdentity.objects.get(user=u).subject, "g-1")

    def test_email_change_in_workspace_follows_the_google_id(self):
        u = _person()
        self.match()
        self.assertEqual(self.match(email="asha.rao@careers360.com"), u)
        u.refresh_from_db()
        self.assertEqual(u.email, "asha.rao@careers360.com")
        _person("taken@careers360.com", role="Viewers")
        self.refused("conflict", email="taken@careers360.com")


def _fake_google(app, nonce_holder, key, claims_fn, fetch_error=None):
    """Patch Authlib's network calls; everything else (state, PKCE, ID-token checks) is real."""
    from joserfc import jwt
    meta = {"issuer": "https://accounts.google.com", "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_endpoint": "https://oauth2.googleapis.com/token", "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
            "id_token_signing_alg_values_supported": ["RS256"]}
    jwks = {"keys": [key.as_dict(private=False)]}

    def fetch_access_token(**kw):
        if fetch_error:
            raise fetch_error
        signing_key = claims_fn.get("_key", key)
        claims = {k: v for k, v in claims_fn["claims"](nonce_holder["nonce"]).items()}
        return {"access_token": "at", "token_type": "Bearer", "expires_in": 3600,
                "id_token": jwt.encode({"alg": "RS256", "kid": signing_key.kid}, claims, signing_key)}
    return [patch.object(app, "load_server_metadata", return_value=meta),
            patch.object(app, "fetch_jwk_set", return_value=jwks),
            patch.object(app, "fetch_access_token", side_effect=fetch_access_token)]


@SSO
class SSOFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from joserfc.jwk import RSAKey
        cls.key = RSAKey.generate_key(2048, parameters={"kid": "k1", "alg": "RS256", "use": "sig"})
        cls.other_key = RSAKey.generate_key(2048, parameters={"kid": "k2", "alg": "RS256", "use": "sig"})

    def setUp(self):
        import time
        from . import sso
        self.app = sso.google()
        self.nonce = {}
        self.spec = {"claims": lambda nonce: {
            "iss": "https://accounts.google.com", "aud": CLIENT_ID, "azp": CLIENT_ID, "sub": "g-1",
            "email": "asha@careers360.com", "email_verified": True, "hd": "careers360.com", "nonce": nonce,
            "iat": int(time.time()), "exp": int(time.time()) + 3600, "given_name": "Asha", "family_name": "Rao"}}

    def start(self, next_url="/queries/"):
        with _fake_google(self.app, self.nonce, self.key, self.spec)[0]:
            r = self.client.get("/login/google/", {"next": next_url})
        self.assertEqual(r.status_code, 302)
        q = parse_qs(urlsplit(r["Location"]).query)
        self.nonce["nonce"] = q["nonce"][0]
        return r, q

    def finish(self, q, fetch_error=None):
        patches = _fake_google(self.app, self.nonce, self.key, self.spec, fetch_error)
        with patches[0], patches[1], patches[2]:
            return self.client.get("/login/google/callback/", {"code": "c", "state": q["state"][0]})

    def error_shown(self):
        return self.client.get("/login/").content.decode()

    def test_start_sends_pkce_state_nonce_and_workspace_hint(self):
        r, q = self.start()
        self.assertTrue(r["Location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        self.assertEqual(q["client_id"], [CLIENT_ID])
        self.assertEqual(q["redirect_uri"], ["http://testserver/login/google/callback/"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["hd"], ["*"])
        self.assertEqual(q["prompt"], ["select_account"])
        self.assertIn("openid", q["scope"][0])
        for k in ("state", "nonce", "code_challenge"):
            self.assertTrue(q[k][0])

    @override_settings(SSO_ALLOWED_DOMAINS=["careers360.com"])
    def test_single_domain_hint(self):
        _, q = self.start()
        self.assertEqual(q["hd"], ["careers360.com"])

    def test_full_sign_in(self):
        u = _person()
        _, q = self.start("/queries/")
        r = self.finish(q)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/queries/")
        self.assertEqual(int(self.client.session["_auth_user_id"]), u.pk)
        self.assertTrue(LoginEvent.objects.filter(method="google", ok=True, user=u).exists())
        self.assertEqual(self.client.get("/queries/").status_code, 200)
        # group permissions still work (the backend extends ModelBackend)
        u = User.objects.get(pk=u.pk)
        self.assertTrue(u.has_perm("dash.run_adhoc") and u.has_perm("dash.download_data"))

    def test_both_issuer_forms_accepted(self):
        _person()
        base = self.spec["claims"]
        self.spec["claims"] = lambda n: {**base(n), "iss": "accounts.google.com"}
        _, q = self.start()
        self.finish(q)
        self.assertIn("_auth_user_id", self.client.session)

    def _rejected(self, reason="bad_token", **override):
        _person()
        base = self.spec["claims"]
        self.spec["claims"] = lambda n: {**base(n), **override}
        _, q = self.start()
        r = self.finish(q)
        self.assertEqual(r["Location"], "/login/")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(LoginEvent.objects.filter(method="google", ok=False, reason=reason).exists(), reason)

    def test_wrong_audience_rejected(self):
        self._rejected(aud="someone-else.apps.googleusercontent.com", azp="someone-else.apps.googleusercontent.com")

    def test_wrong_issuer_rejected(self):
        self._rejected(iss="https://evil.example.com")

    def test_wrong_nonce_rejected(self):
        self._rejected(nonce="replayed")

    def test_expired_token_rejected(self):
        self._rejected(exp=1_000_000_000, iat=999_999_000)

    def test_unknown_signing_key_rejected(self):
        self.spec["_key"] = self.other_key
        self._rejected()

    def test_not_added_shows_a_clear_message(self):
        _, q = self.start()
        self.finish(q)
        page = self.error_shown()
        self.assertIn("hasn&#x27;t been added", page)
        self.assertIn("asha@careers360.com", page)
        self.assertTrue(LoginEvent.objects.filter(reason="not_added", email="asha@careers360.com").exists())

    def test_cancel_state_and_network_errors_are_friendly(self):
        from authlib.integrations.base_client.errors import OAuthError
        from requests import ConnectionError as ReqConnError
        r = self.client.get("/login/google/callback/", {"error": "access_denied", "state": "x"})
        self.assertEqual(r["Location"], "/login/")
        self.assertIn("cancelled", self.error_shown())
        r = self.client.get("/login/google/callback/", {"code": "c", "state": "never-issued"})
        self.assertIn("another tab", self.error_shown())
        _, q = self.start()
        self.finish(q, fetch_error=OAuthError("invalid_grant"))
        self.assertIn("couldn&#x27;t complete", self.error_shown())
        _, q = self.start()
        self.finish(q, fetch_error=ReqConnError("down"))
        self.assertIn("Couldn&#x27;t reach Google", self.error_shown())
        self.assertEqual(set(LoginEvent.objects.values_list("reason", flat=True)),
                         {"cancelled", "expired", "google_error", "network"})

    def test_state_is_single_use(self):
        _person()
        _, q = self.start()
        self.finish(q)
        self.client.post("/logout/")
        self.finish(q)                                   # replaying the same callback
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_next_is_cleaned(self):
        _person()
        _, q = self.start("https://evil.example.com/x")
        self.assertEqual(self.finish(q)["Location"], "/")

    def test_wrong_host_goes_to_site_url_first(self):
        r = self.client.get("/login/google/?next=/queries/", HTTP_HOST="localhost")
        self.assertEqual(r["Location"], "http://testserver/login/google/?next=/queries/")
        r = self.client.get("/login/", HTTP_HOST="localhost")
        self.assertEqual(r["Location"], "http://testserver/login/")

    @override_settings(GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="")
    def test_not_configured_page_explains(self):
        page = self.client.get("/login/").content.decode()
        self.assertIn("set up yet", page)
        self.assertIn("sso_login_link", page)
        self.assertNotIn('id="googleBtn"', page)


@SSO
class LoginLinkTests(TestCase):
    def setUp(self):
        from . import sso
        self.u = _person()
        self.token = sso.create_link(self.u, 10, "ops")

    def test_only_the_hash_is_stored(self):
        link = LoginLink.objects.get()
        self.assertNotEqual(link.token_hash, self.token)
        self.assertNotIn(self.token, str(LoginLink.objects.values().get()))

    def test_get_shows_confirm_and_does_not_use_it(self):
        for _ in range(3):
            r = self.client.get(f"/login/link/{self.token}/")
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, 'id="useLink"')
        self.assertIsNone(LoginLink.objects.get().used_at)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_post_signs_in_once(self):
        r = self.client.post(f"/login/link/{self.token}/")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.u.pk)
        self.client.post("/logout/")
        r = self.client.post(f"/login/link/{self.token}/")
        self.assertEqual(r.status_code, 410)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(list(LoginEvent.objects.filter(method="link").values_list("ok", flat=True)), [False, True])

    def test_expired_wrong_and_inactive_are_refused(self):
        from datetime import timedelta
        from django.utils import timezone
        LoginLink.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.post(f"/login/link/{self.token}/").status_code, 410)
        self.assertEqual(self.client.get("/login/link/not-a-token/").status_code, 410)
        from . import sso
        t2 = sso.create_link(self.u, 10)
        self.u.is_active = False
        self.u.save()
        self.assertEqual(self.client.post(f"/login/link/{t2}/").status_code, 410)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_command_prints_a_working_link(self):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command("sso_login_link", "ASHA@careers360.com", stdout=out, stderr=StringIO())
        url = out.getvalue().strip()
        self.assertTrue(url.startswith("http://testserver/login/link/"))
        self.assertEqual(self.client.post(urlsplit(url).path).status_code, 302)
        self.assertTrue(LoginEvent.objects.filter(method="link_issued", user=self.u).exists())


@SSO
class SessionTests(TestCase):
    def setUp(self):
        self.u = _person()
        self.client.force_login(self.u)

    def test_logout_is_post_only_and_logged(self):
        self.assertEqual(self.client.get("/logout/").status_code, 405)
        r = self.client.post("/logout/")
        self.assertEqual(r["Location"], "/login/?signed_out=1")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(LoginEvent.objects.filter(method="logout", user=self.u).exists())
        self.assertContains(self.client.get("/login/?signed_out=1"), "still signed in to Google")

    def test_deactivated_user_is_signed_out_on_next_request(self):
        self.assertEqual(self.client.get("/queries/").status_code, 200)
        User.objects.filter(pk=self.u.pk).update(is_active=False)
        self.assertEqual(self.client.get("/queries/").status_code, 302)

    def test_sign_out_everywhere_ends_sessions(self):
        from . import sso
        sso.sign_out_everywhere(User.objects.get(pk=self.u.pk))
        self.assertEqual(self.client.get("/queries/").status_code, 302)

    def test_session_length(self):
        from django.conf import settings
        self.assertEqual(settings.SESSION_COOKIE_AGE, int(settings.SESSION_HOURS * 3600))
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertEqual(settings.AUTHENTICATION_BACKENDS, ["dash.sso.SSOBackend"])


@SSO
class AppWideTests(TestCase):
    def test_every_api_url_gives_401_json_when_signed_out(self):
        for url in ["/api/run/", "/api/analyze/", "/api/analyze/ai/", "/api/query/1/", "/api/query/1/download/",
                    "/api/download/", "/api/databases/", "/api/schema/x/"]:
            for method in (self.client.get, self.client.post):
                r = method(url)
                self.assertEqual(r.status_code, 401, url)
                self.assertEqual(r.json()["code"], "signed_out")

    def test_signed_out_form_post_returns_to_the_page(self):
        r = self.client.post("/dashboards/5/settings/", {"name": "x"},
                             HTTP_REFERER="http://testserver/dashboards/5/?edit=1")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/login/?next=/dashboards/5/%3Fedit%3D1")
        r = self.client.post("/query/1/delete/", HTTP_REFERER="https://evil.example.com/")
        self.assertEqual(r["Location"], "/login/?next=/")

    def test_names_shown_instead_of_usernames(self):
        me = _person("asha@careers360.com", first_name="Asha", last_name="Rao")
        other = _person("ravi@careers360.in", first_name="Ravi", last_name="K")
        Query.objects.create(name="q-other", sql="SELECT 1", owner=other)
        self.client.force_login(me)
        page = self.client.get("/queries/?scope=all").content.decode()
        self.assertIn("Ravi K", page)
        self.assertIn("Asha Rao", page)                   # nav
        self.assertNotIn("ravi@careers360.in</td>", page)

    def test_csrf_failure_page_is_friendly(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.force_login(_person())
        r = c.post("/dashboards/new/", {"name": "x"})
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "reload", status_code=403)

    def test_login_page_hides_the_app_nav(self):
        page = self.client.get("/login/").content.decode()
        self.assertNotIn(">Queries<", page)
        self.assertIn('id="googleBtn"', page)
        self.assertIn("@academia360.in", page)


@SSO
class AdminSSOTests(TestCase):
    def setUp(self):
        self.admin = _person("boss@careers360.com", role="Admins", is_staff=True, is_superuser=True)   # the Owner
        self.client.force_login(self.admin)

    def test_admin_login_and_password_pages(self):
        anon = self.client_class()
        r = anon.get("/admin/login/?next=/admin/dash/query/")
        self.assertEqual(r["Location"], "/login/?next=/admin/dash/query/")
        self.assertTrue(anon.get("/admin/")["Location"].startswith("/admin/login/"))
        self.assertEqual(self.client.get("/admin/password_change/").status_code, 404)
        self.assertEqual(self.client.get(f"/admin/auth/user/{self.admin.pk}/password/").status_code, 404)

    def test_admin_logout_signs_out(self):
        r = self.client.post("/admin/logout/")
        self.assertEqual(r["Location"], "/login/?signed_out=1")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_add_person_by_email_and_role(self):
        page = self.client.get("/admin/auth/user/add/").content.decode()
        self.assertNotIn("password", page.lower().split("<form")[1].split("</form>")[0].replace("password_change", ""))
        r = self.client.post("/admin/auth/user/add/", {"email": "new.person@entrance360.in", "role": "analyst",
                                                       "first_name": "", "last_name": ""})
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        u = User.objects.get(email="new.person@entrance360.in")
        self.assertEqual(u.username, "new.person@entrance360.in")
        self.assertFalse(u.has_usable_password())
        self.assertTrue(u.has_perm("dash.run_adhoc"))

    def test_add_person_refuses_duplicates_and_other_domains(self):
        analysts = "analyst"
        for email in ["BOSS@careers360.com", "someone@gmail.com", ""]:
            r = self.client.post("/admin/auth/user/add/", {"email": email, "role": analysts})
            self.assertEqual(r.status_code, 200, email)
        self.assertEqual(User.objects.count(), 1)

    def test_users_cannot_be_deleted_and_list_shows_people(self):
        _person("ravi@careers360.in", role="Viewers")
        page = self.client.get("/admin/auth/user/").content.decode()
        self.assertIn("ravi@careers360.in", page)
        self.assertIn("Viewer", page)
        self.assertIn("Owner</b>", page)
        self.assertNotIn('value="delete_selected"', page)
        self.assertEqual(self.client.get(f"/admin/auth/user/{self.admin.pk}/delete/").status_code, 403)

    def test_sign_out_everywhere_action(self):
        victim = _person("ravi@careers360.in", role="Viewers")
        other = self.client_class()
        other.force_login(victim)
        self.client.post("/admin/auth/user/", {"action": "sign_out_everywhere", "_selected_action": [victim.pk]})
        self.assertEqual(other.get("/queries/").status_code, 302)
        self.assertTrue(LoginEvent.objects.filter(method="admin_signout", user=victim).exists())

    def test_changing_email_unlinks_google(self):
        from . import sso
        p = _person()
        sso.match_user(_claims())
        r = self.client.post(f"/admin/auth/user/{p.pk}/change/", {
            "email": "asha.new@careers360.com", "first_name": "Asha", "last_name": "Rao", "is_active": "on",
            "role": "analyst", "sso-TOTAL_FORMS": "1", "sso-INITIAL_FORMS": "1",
            "sso-MIN_NUM_FORMS": "0", "sso-MAX_NUM_FORMS": "1", "sso-0-id": SSOIdentity.objects.get().pk,
            "sso-0-user": p.pk})
        self.assertEqual(r.status_code, 302, r.content.decode()[:3000])
        self.assertFalse(SSOIdentity.objects.exists())

    def test_add_user_command(self):
        from io import StringIO
        from django.core.management import call_command
        old = User.objects.create(username="admin1")
        call_command("sso_add_user", "a1@careers360.in", "--role", "Approver", "--existing", "admin1",
                     stdout=StringIO())
        old.refresh_from_db()
        self.assertEqual(old.email, "a1@careers360.in")
        self.assertTrue(old.has_perm("dash.approve_query"))
        call_command("sso_add_user", "x@careers360.com", "y@entrance360.com", "--role", "viewers", stdout=StringIO())
        self.assertEqual(User.objects.filter(groups__name="Viewers").count(), 2)
        from django.core.management.base import CommandError
        for bad in (["z@gmail.com", "--role", "Viewer"], ["x@careers360.com", "--role", "Viewer"],
                    ["q@careers360.com", "--role", "Boss"]):
            with self.assertRaises(CommandError):
                call_command("sso_add_user", *bad, stdout=StringIO())


class SSOSettingsTests(TestCase):
    def check(self, debug=True, cid="", secret="", domains=None, site="http://127.0.0.1:8000",
              hosts=("localhost", "127.0.0.1")):
        import settings as project_settings
        return project_settings.check_sso(debug, cid, secret, domains or [], site, list(hosts))

    def test_startup_checks(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.check(cid="a", secret="b", domains=["careers360.com"]), [])
        self.assertTrue(self.check(cid="a"))                                   # secret missing
        self.assertTrue(self.check(cid="a", secret="b"))                       # no domains
        self.assertTrue(self.check(debug=False))                               # no Google in production
        ok_prod = dict(debug=False, cid="a", secret="b", domains=["careers360.com"], hosts=["dash.careers360.com"])
        self.assertEqual(self.check(site="https://dash.careers360.com", **ok_prod), [])
        self.assertTrue(self.check(site="http://dash.careers360.com", **ok_prod))     # https required
        self.assertTrue(self.check(site="https://other.com", **ok_prod))             # host not allowed
        self.assertTrue(self.check(site="", **ok_prod))
        self.assertTrue(self.check(site="https://dash.careers360.com/app", **ok_prod))


class SSOMigrationTests(TestCase):
    def test_password_wipe(self):
        import importlib
        from django.apps import apps as global_apps
        mig = importlib.import_module("dash.migrations.0012_sso")
        u = User.objects.create_user("legacy", password="pw-123-xyz")
        Query.objects.create(name="kept", sql="SELECT 1", owner=u)
        mig.wipe_passwords(global_apps, None)
        u.refresh_from_db()
        self.assertFalse(u.has_usable_password())
        self.assertTrue(Query.objects.filter(owner=u, name="kept").exists())


@override_settings(CACHES=LOCMEM)
class ThresholdCacheTests(TestCase):
    def test_changing_health_thresholds_recomputes_the_verdict(self):
        """Lowering HEALTH_WARN_ROWS in .env must take effect at once, not after the cache expires."""
        from django.core.cache import cache
        from . import analyzer
        cache.clear()
        calls = []
        with patch.object(analyzer, "_analyze", side_effect=lambda *a: calls.append(a) or {"level": "fast"}):
            analyzer.analyze("SELECT 1", None)
            analyzer.analyze("SELECT 1", None)
            self.assertEqual(len(calls), 1)                      # cached
            with override_settings(HEALTH_WARN_ROWS=100_000):
                analyzer.analyze("SELECT 1", None)
            self.assertEqual(len(calls), 2)                      # new thresholds -> fresh check



@SSO
class SSOSecurityTests(TestCase):
    def test_next_can_never_leave_the_site(self):
        from django.test import RequestFactory
        from . import sso
        req = RequestFactory().get("/", HTTP_HOST="testserver")
        for bad in ["http://testserver//evil.com", "//evil.com", "/\\evil.com", "http://testserver/\\evil.com",
                    "https://evil.com/x", "http://testserver/%5Cevil.com\\x", "javascript:alert(1)",
                    "/login/google/", "/logout/"]:
            self.assertEqual(sso.clean_next(req, bad), "/", bad)
        self.assertEqual(sso.clean_next(req, "http://testserver/dashboards/3/?edit=1"), "/dashboards/3/?edit=1")
        self.assertEqual(sso.clean_next(req, "/queries/?scope=mine"), "/queries/?scope=mine")

    def test_admin_cannot_take_over_the_owner_or_other_admins(self):
        boss = _person("boss@careers360.com", role="Admins", is_staff=True, is_superuser=True)
        helper = _person("helper@careers360.com", role="Admins", is_staff=True)
        other_admin = _person("other@careers360.com", role="Admins", is_staff=True)
        plain = _person("plain@careers360.com", role="Viewers")
        self.client.force_login(helper)
        for target in (boss, other_admin):
            self.assertEqual(self.client.post(f"/admin/auth/user/{target.pk}/change/",
                                              {"email": "mine@careers360.com", "is_active": "on"}).status_code, 403)
            target.refresh_from_db()
            self.assertNotEqual(target.email, "mine@careers360.com")
        self.assertEqual(self.client.get(f"/admin/auth/user/{plain.pk}/change/").status_code, 200)
        for action in ("turn_off_access", "sign_out_everywhere"):
            self.client.post("/admin/auth/user/", {"action": action,
                                                   "_selected_action": [boss.pk, helper.pk, other_admin.pk, plain.pk]})
        for u in (boss, helper, other_admin, plain):
            u.refresh_from_db()
        self.assertTrue(boss.is_active and helper.is_active and other_admin.is_active)
        self.assertFalse(plain.is_active)
        self.assertFalse(LoginEvent.objects.filter(method="admin_signout", user__in=[boss, helper, other_admin]).exists())

    def test_actions_need_change_permission(self):
        from django.contrib.auth.models import Permission
        viewer_staff = _person("looker@careers360.com", role="Viewers", is_staff=True)
        viewer_staff.user_permissions.add(Permission.objects.get(codename="view_user"))
        plain = _person("plain@careers360.com", role="Viewers")
        self.client.force_login(viewer_staff)
        page = self.client.get("/admin/auth/user/").content.decode()
        self.assertNotIn('value="turn_off_access"', page)
        self.client.post("/admin/auth/user/", {"action": "turn_off_access", "_selected_action": [plain.pk]})
        plain.refresh_from_db()
        self.assertTrue(plain.is_active)


# ================================================================ Owner / Admin roles and the audit log
from django.db import IntegrityError, transaction  # noqa: E402

import re  # noqa: E402

from .models import AuditLog, Dashboard, LogProtected  # noqa: E402


def _owner(email="owner@careers360.com"):
    return _person(email, role="Admins", is_staff=True, is_superuser=True)


def _admin(email="adm@careers360.com"):
    return _person(email, role="Admins", is_staff=True)


@SSO
class RoleRuleTests(TestCase):
    def setUp(self):
        self.owner, self.adm = _owner(), _admin()
        self.appr = _person("appr@careers360.com", role="Approvers")
        self.ana = _person("ana@careers360.com", role="Analysts")
        self.view = _person("view@careers360.com", role="Viewers")

    def test_role_of_and_assignable(self):
        from . import roles
        self.assertEqual([roles.role_of(u) for u in (self.owner, self.adm, self.appr, self.ana, self.view)],
                         ["owner", "admin", "approver", "analyst", "viewer"])
        self.assertEqual(roles.assignable_roles(self.owner), ["admin", "approver", "analyst", "viewer"])
        self.assertEqual(roles.assignable_roles(self.adm), ["approver", "analyst", "viewer"])
        for u in (self.appr, self.ana, self.view):
            self.assertEqual(roles.assignable_roles(u), [])

    def test_who_can_manage_whom(self):
        from . import roles
        cm = roles.can_manage
        self.assertTrue(all(cm(self.owner, u) for u in (self.adm, self.appr, self.ana, self.view)))
        self.assertFalse(cm(self.owner, self.owner))
        self.assertTrue(all(cm(self.adm, u) for u in (self.appr, self.ana, self.view)))
        self.assertFalse(cm(self.adm, self.owner) or cm(self.adm, _admin("adm2@careers360.com")) or cm(self.adm, self.adm))
        self.assertFalse(any(cm(self.appr, u) for u in (self.ana, self.view)))

    def test_set_role_checks_the_actor(self):
        from . import roles
        with self.assertRaises(roles.RoleError):
            roles.set_role(self.view, "admin", actor=self.adm)          # Admins can't make Admins
        with self.assertRaises(roles.RoleError):
            roles.set_role(self.owner, "viewer", actor=self.adm)        # nobody demotes the Owner
        with self.assertRaises(roles.RoleError):
            roles.set_role(self.adm, "viewer", actor=self.adm)          # not yourself
        roles.set_role(self.view, "approver", actor=self.adm)
        self.assertEqual(roles.role_of(User.objects.get(pk=self.view.pk)), "approver")
        roles.set_role(self.view, "admin", actor=self.owner)
        v = User.objects.get(pk=self.view.pk)
        self.assertTrue(v.is_staff)
        self.assertEqual(list(v.groups.values_list("name", flat=True)), ["Admins"])   # exactly one role
        roles.set_role(v, "viewer", actor=self.owner)
        self.assertFalse(User.objects.get(pk=v.pk).is_staff)

    def test_admins_can_do_everything_in_the_app(self):
        adm = User.objects.get(pk=self.adm.pk)
        for perm in ("run_adhoc", "approve_query", "use_ai", "download_data", "change_query", "delete_query",
                     "add_dashboard", "view_auditlog", "view_loginevent", "add_user", "change_user"):
            self.assertTrue(adm.has_perm(f"dash.{perm}") or adm.has_perm(f"auth.{perm}"), perm)
        self.assertFalse(adm.has_perm("auth.delete_user"))


@SSO
class OwnerTests(TestCase):
    def test_only_one_owner_in_the_database(self):
        _owner()
        with self.assertRaises(IntegrityError), transaction.atomic():
            _person("second@careers360.com", role="Admins", is_staff=True, is_superuser=True)

    def test_transfer_ownership(self):
        from . import roles
        owner, adm, ana = _owner(), _admin(), _person("ana@careers360.com", role="Analysts")
        with self.assertRaises(roles.RoleError):
            roles.transfer_ownership(owner, actor=adm)               # only the Owner hands over
        with self.assertRaises(roles.RoleError):
            roles.transfer_ownership(ana, actor=owner)               # only to an Admin
        roles.transfer_ownership(adm, actor=owner)
        self.assertEqual(roles.current_owner(), User.objects.get(pk=adm.pk))
        self.assertEqual(roles.role_of(User.objects.get(pk=owner.pk)), "admin")
        e = AuditLog.objects.get(action="owner.transfer")
        self.assertEqual(e.changes["owner"], ["owner@careers360.com", "adm@careers360.com"])

    def test_transfer_from_the_admin_panel_with_confirm(self):
        owner, adm = _owner(), _admin()
        self.client.force_login(owner)
        r = self.client.post("/admin/auth/user/", {"action": "transfer_ownership", "_selected_action": [adm.pk]})
        self.assertContains(r, 'id="confirmTransfer"')
        self.assertFalse(User.objects.get(pk=adm.pk).is_superuser)  # nothing yet
        self.client.post("/admin/auth/user/", {"action": "transfer_ownership", "_selected_action": [adm.pk],
                                               "confirm": "yes"})
        self.assertTrue(User.objects.get(pk=adm.pk).is_superuser)
        self.assertFalse(User.objects.get(pk=owner.pk).is_superuser)

    def test_admins_dont_get_the_transfer_action(self):
        _owner()
        adm = _admin()
        self.client.force_login(adm)
        self.assertNotContains(self.client.get("/admin/auth/user/"), 'value="transfer_ownership"')
        r = self.client.post("/admin/auth/user/", {"action": "transfer_ownership", "_selected_action": [adm.pk],
                                                   "confirm": "yes"})
        self.assertFalse(User.objects.get(pk=adm.pk).is_superuser)

    def test_set_owner_command(self):
        from io import StringIO
        from django.core.management import call_command
        from . import roles
        old = User.objects.create(username="admin")
        call_command("sso_set_owner", "me@careers360.com", "--existing", "admin", stdout=StringIO())
        self.assertEqual(roles.current_owner().email, "me@careers360.com")
        call_command("sso_set_owner", "new.boss@careers360.in", stdout=StringIO())     # bootstrap a new person
        self.assertEqual(roles.current_owner().email, "new.boss@careers360.in")
        self.assertEqual(roles.role_of(User.objects.get(pk=old.pk)), "admin")
        self.assertEqual(User.objects.filter(is_superuser=True).count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="owner.transfer", source="command").exists())


@SSO
class RoleAdminPanelTests(TestCase):
    def setUp(self):
        self.owner, self.adm = _owner(), _admin()

    def roles_offered(self, as_user, url="/admin/auth/user/add/"):
        self.client.force_login(as_user)
        page = self.client.get(url).content.decode()
        return re.findall(r'<option value="(\w+)"', page.split('name="role"')[1].split("</select>")[0]) \
            if 'name="role"' in page else []

    def test_role_choices_depend_on_who_is_asking(self):
        self.assertEqual(self.roles_offered(self.owner), ["admin", "approver", "analyst", "viewer"])
        self.assertEqual(self.roles_offered(self.adm), ["approver", "analyst", "viewer"])

    def test_admin_cannot_post_the_admin_role(self):
        self.client.force_login(self.adm)
        r = self.client.post("/admin/auth/user/add/", {"email": "sneaky@careers360.com", "role": "admin"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(email="sneaky@careers360.com").exists())
        r = self.client.post("/admin/auth/user/add/", {"email": "ok@careers360.com", "role": "approver"})
        self.assertEqual(r.status_code, 302)
        from . import roles
        self.assertEqual(roles.role_of(User.objects.get(email="ok@careers360.com")), "approver")

    def test_admin_promotes_and_owner_adds_admins(self):
        from . import roles
        ana = _person("ana@careers360.com", role="Analysts")
        self.client.force_login(self.adm)
        r = self.client.post(f"/admin/auth/user/{ana.pk}/change/", {
            "email": ana.email, "first_name": "", "last_name": "", "is_active": "on", "role": "approver",
            "sso-TOTAL_FORMS": "0", "sso-INITIAL_FORMS": "0", "sso-MIN_NUM_FORMS": "0", "sso-MAX_NUM_FORMS": "1"})
        self.assertEqual(r.status_code, 302, r.content.decode()[:1500])
        self.assertEqual(roles.role_of(User.objects.get(pk=ana.pk)), "approver")
        self.client.force_login(self.owner)
        r = self.client.post("/admin/auth/user/add/", {"email": "adm2@careers360.in", "role": "admin"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(User.objects.get(email="adm2@careers360.in").is_staff)

    def test_own_page_has_no_role_or_active_switch(self):
        self.client.force_login(self.adm)
        page = self.client.get(f"/admin/auth/user/{self.adm.pk}/change/").content.decode()
        self.assertNotIn('name="role"', page)
        self.assertNotIn('name="is_active"', page)
        self.assertEqual(self.roles_offered(self.adm, f"/admin/auth/user/{self.adm.pk}/change/"), [])

    def test_owner_page_is_view_only_for_admins(self):
        self.client.force_login(self.adm)
        page = self.client.get(f"/admin/auth/user/{self.owner.pk}/change/").content.decode()
        self.assertNotIn('name="email"', page)
        self.assertIn("Owner", page)

    def test_groups_page_is_read_only(self):
        self.client.force_login(self.owner)
        page = self.client.get("/admin/auth/group/").content.decode()
        for name in ("Admins", "Approvers", "Analysts", "Viewers"):
            self.assertIn(name, page)
        self.assertEqual(self.client.get("/admin/auth/group/add/").status_code, 403)
        g = Group.objects.get(name="Approvers")
        self.client.post(f"/admin/auth/group/{g.pk}/change/", {"name": "Hacked", "permissions": []})
        self.assertEqual(Group.objects.get(pk=g.pk).name, "Approvers")


@SSO
class AuditLogTests(TestCase):
    def setUp(self):
        self.owner = _owner()
        self.client.force_login(self.owner)

    def entries(self, action):
        return list(AuditLog.objects.filter(action=action))

    def test_people_changes_are_logged_with_actor_and_source(self):
        from . import roles
        self.client.post("/admin/auth/user/add/", {"email": "new@careers360.com", "role": "analyst"})
        u = User.objects.get(email="new@careers360.com")
        self.assertTrue(self.entries("user.add"))
        role = self.entries("user.role")[0]
        self.assertEqual((role.actor_label, role.source, role.changes["role"]),
                         ("owner@careers360.com", "admin", [None, "Analyst"]))
        self.client.post("/admin/auth/user/", {"action": "turn_off_access", "_selected_action": [u.pk]})
        off = self.entries("user.deactivate")[0]
        self.assertEqual((off.target_label, off.changes["is_active"]), ("new@careers360.com", [True, False]))
        self.client.post("/admin/auth/user/", {"action": "sign_out_everywhere", "_selected_action": [u.pk]})
        self.assertTrue(self.entries("user.signout_all"))
        roles.set_role(User.objects.get(pk=u.pk), "viewer")
        self.assertEqual(self.entries("user.role")[0].changes["role"], ["Analyst", "Viewer"])

    def test_query_lifecycle_and_approvals_are_logged(self):
        q = Query.objects.create(name="q1", sql="SELECT 1", owner=self.owner)
        q.sql = "SELECT 2"
        q.save()
        change = self.entries("query.change")[0]
        self.assertEqual(change.changes["sql"], ["SELECT 1", "SELECT 2"])
        from .models import QueryReview
        QueryReview.objects.create(query=q, action="approved", actor=self.owner, note="fine")
        self.assertTrue(self.entries("approval.approved"))
        q.delete()
        d = self.entries("query.delete")[0]
        self.assertEqual(d.changes["deleted"]["sql"], "SELECT 2")
        r = QueryReview.objects.get()
        self.assertIsNone(r.query)
        self.assertEqual(r.query_name, "q1")                 # approval history survives the delete

    def test_dashboards_and_widgets_are_logged(self):
        q = Query.objects.create(name="q1", sql="SELECT 1", owner=self.owner)
        r = self.client.post("/dashboards/new/", {"name": "Board A"})
        board = Dashboard.objects.get(name="Board A")
        self.assertEqual(self.entries("dashboard.add")[0].source, "web")
        self.client.post(f"/dashboards/{board.pk}/widgets/add/", {"query": q.pk, "width": 3})
        self.assertTrue(self.entries("widget.add"))
        self.client.post(f"/dashboards/{board.pk}/publish/", {"published": "1"})
        self.assertTrue(self.entries("dashboard.publish"))
        self.client.post(f"/dashboards/{board.pk}/delete/")
        self.assertTrue(self.entries("dashboard.archive"))                         # archived, not deleted

    def test_sign_in_links_google_and_is_logged(self):
        from . import sso
        p = _person("asha@careers360.com", role="Analysts")
        sso.match_user(_claims())
        self.assertTrue(self.entries("user.link_google"))
        SSOIdentity.objects.filter(user=p).delete()
        self.assertTrue(self.entries("user.unlink_google"))


@SSO
class LogsAreKeptTests(TestCase):
    def test_no_log_can_be_changed_or_deleted(self):
        from .models import DownloadLog, LoginEvent, QueryAnalysis, QueryReview
        owner = _owner()
        q = Query.objects.create(name="q", sql="SELECT 1", owner=owner)
        rows = [QueryRun.objects.create(user=owner, sql="SELECT 1"),
                QueryAnalysis.objects.create(sql_hash="x", source="builtin"),
                QueryReview.objects.create(query=q, action="requested", actor=owner),
                DownloadLog.objects.create(user=owner, sql="SELECT 1", fmt="csv"),
                LoginEvent.objects.create(method="google", ok=True),
                AuditLog.objects.get(action="query.add")]
        for row in rows:
            with self.assertRaises(LogProtected, msg=type(row).__name__):
                row.delete()
            with self.assertRaises(LogProtected, msg=type(row).__name__):
                type(row).objects.all().delete()
            with self.assertRaises(LogProtected, msg=type(row).__name__):
                row.save()
        from . import sso
        sso.create_link(owner, 5)
        with self.assertRaises(LogProtected):
            LoginLink.objects.all().delete()

    def test_admin_offers_no_delete_even_to_the_owner(self):
        owner = _owner()
        self.client.force_login(owner)
        for model in ("auditlog", "loginevent", "loginlink", "queryrun", "queryanalysis", "queryreview", "downloadlog"):
            page = self.client.get(f"/admin/dash/{model}/").content.decode()
            self.assertEqual(self.client.get(f"/admin/dash/{model}/").status_code, 200, model)
            self.assertNotIn('value="delete_selected"', page, model)
            self.assertEqual(self.client.get(f"/admin/dash/{model}/add/").status_code, 403, model)

    def test_users_with_history_survive(self):
        owner = _owner()
        ana = _person("ana@careers360.com", role="Analysts")
        QueryRun.objects.create(user=ana, sql="SELECT 1")
        self.client.force_login(owner)
        self.assertEqual(self.client.get(f"/admin/auth/user/{ana.pk}/delete/").status_code, 403)


class OwnerMigrationTests(TestCase):
    def test_mixed_old_data_ends_with_one_owner_and_one_role_each(self):
        import importlib
        from django.apps import apps as global_apps
        from django.db import connection
        mig = importlib.import_module("dash.migrations.0013_owner_admin_audit")
        idx = importlib.import_module("dash.migrations.0014_one_owner_all_databases")
        # MySQL commits on DDL, which would leak rows into other tests: there, keep the index and
        # simulate the "second superuser" as a staff account instead.
        two_owners = connection.vendor != "mysql"
        if two_owners:
            idx.drop_one_owner_index(connection)                      # simulate the pre-upgrade database
        try:
            first = User.objects.create(username="first", email="first@careers360.com", is_superuser=True,
                                        is_staff=True)
            second = User.objects.create(username="second", is_superuser=two_owners, is_staff=True)
            staff = User.objects.create(username="staffer", is_staff=True)
            multi = User.objects.create(username="multi")
            multi.groups.add(Group.objects.get(name="Viewers"), Group.objects.get(name="Approvers"))
            mig.owner_and_admins(global_apps, None)
        finally:
            if two_owners:
                idx.create_one_owner_index(connection)
        from . import roles
        got = {u.username: roles.role_of(u) for u in User.objects.filter(pk__in=[first.pk, second.pk, staff.pk,
                                                                                 multi.pk])}
        self.assertEqual(got, {"first": "owner", "second": "admin", "staffer": "admin", "multi": "approver"})
        self.assertEqual(User.objects.get(pk=multi.pk).groups.count(), 1)
        if two_owners:
            self.assertTrue(AuditLog.objects.filter(source="migration", target_label="second").exists())


# ================================================================ production foundation
class EnvParsingTests(TestCase):
    def test_inline_comments_quotes_and_export(self):
        import settings as project_settings
        p = project_settings._parse_env_value
        self.assertEqual(p("1     # only behind the ALB"), "1")
        self.assertEqual(p("'a # not a comment'"), "a # not a comment")
        self.assertEqual(p('"quoted"  # c'), "quoted")
        self.assertEqual(p("abc#def"), "abc#def")              # '#' inside a value is kept
        self.assertEqual(p(""), "")


class ProductionSettingsTests(TestCase):
    def problems(self, **kw):
        import settings as s
        args = dict(production=True, debug=False, secret_key="x" * 60, app_db_mysql=True,
                    redis_url="redis://127.0.0.1:6379/0", data_source_key="k" * 40)
        args.update(kw)
        return s.check_production(**args)

    def test_production_must_be_safe(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems(production=False, debug=True, secret_key="", app_db_mysql=False,
                                       redis_url="", data_source_key=""), [])     # development: anything goes
        for bad, needle in [(dict(debug=True), "DEBUG"), (dict(secret_key="dev-only-change-me"), "SECRET_KEY"),
                            (dict(secret_key="short"), "SECRET_KEY"), (dict(app_db_mysql=False), "SQLite"),
                            (dict(redis_url=""), "REDIS_URL"), (dict(data_source_key=""), "DATA_SOURCE_KEY")]:
            msgs = " ".join(self.problems(**bad))
            self.assertIn(needle, msgs, bad)


@override_settings(CACHES=LOCMEM)
class HealthAndHeadersTests(TestCase):
    def test_healthz_works_for_the_load_balancer(self):
        r = self.client.get("/healthz", HTTP_HOST="10.0.3.17")          # ALB probes by private IP
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "database": "ok", "cache": "ok"})
        self.assertEqual(r["Cache-Control"], "no-store")

    def test_healthz_reports_a_broken_database(self):
        from django.db import connection
        with patch.object(connection, "cursor", side_effect=Exception("down")):
            r = self.client.get("/healthz/")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["database"], "error")

    def test_security_headers_on_every_page(self):
        r = self.client.get("/login/")
        self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])
        self.assertIn("object-src 'none'", r["Content-Security-Policy"])
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertIn("camera=()", r["Permissions-Policy"])

    def test_client_ip_behind_the_alb(self):
        from django.test import RequestFactory
        from .security import client_ip
        rf = RequestFactory()
        with override_settings(TRUSTED_PROXY_HOPS=1):
            req = rf.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9", REMOTE_ADDR="10.0.0.5")
            self.assertEqual(client_ip(req), "203.0.113.9")        # the spoofed first entry is ignored
            self.assertEqual(client_ip(rf.get("/", REMOTE_ADDR="10.0.0.5")), "10.0.0.5")
            self.assertEqual(client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="not-an-ip", REMOTE_ADDR="10.0.0.5")),
                             "10.0.0.5")
        with override_settings(TRUSTED_PROXY_HOPS=0):
            self.assertEqual(client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6", REMOTE_ADDR="10.0.0.5")),
                             "10.0.0.5")


class DoctorTests(TestCase):
    def test_doctor_reports_each_part(self):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        with patch("dash.datasources.test_connection", return_value={"version": "MySQL 8", "databases": 3}):
            try:
                call_command("doctor", stdout=out)
            except SystemExit:
                pass
        text = out.getvalue()
        for part in ("app database", "migrations", "cache", "Google sign-in", "owner", "scheduler"):
            self.assertIn(part, text)


# ================================================================ data sources, parameters, cancel
class ParamTests(TestCase):
    def bind(self, sql, specs=(), values=None):
        from . import params
        return params.bind(sql, list(specs), values or {})

    def test_placeholders_are_bound_never_pasted(self):
        sql, args, shown = self.bind("SELECT * FROM t WHERE city = {{ city }} AND note LIKE '%x%' -- {{ ignored }}",
                                     values={"city": "x' OR 1=1 --"})
        self.assertIn("city = %s", sql)
        self.assertIn("LIKE '%%x%%'", sql)                       # literal % survives PyMySQL formatting
        self.assertEqual(args, ["x' OR 1=1 --"])                 # just a string to compare against
        self.assertNotIn("OR 1=1", sql)

    def test_redash_style_quotes_and_embedded_refused(self):
        from . import params
        sql, args, _ = self.bind("SELECT 1 WHERE a = '{{ a }}' AND b = \"{{ a }}\"", values={"a": "v"})
        self.assertEqual((sql.count("%s"), args), (2, ["v", "v"]))
        with self.assertRaises(params.ParamError):
            self.bind("SELECT '%{{ a }}%'", values={"a": "v"})

    def test_no_placeholders_leaves_sql_untouched(self):
        self.assertEqual(self.bind("SELECT 100 % 7 AS m"), ("SELECT 100 % 7 AS m", None, {}))

    def test_types_defaults_and_errors(self):
        from datetime import date
        from . import params
        specs = [{"name": "n", "type": "number"}, {"name": "d", "type": "date", "default": "today"},
                 {"name": "r", "type": "daterange", "default": "last_7_days"},
                 {"name": "c", "type": "dropdown", "options": ["A", "B"]}]
        sql = "SELECT {{ n }}, {{ d }}, {{ r.start }}, {{ r.end }}, {{ c }}"
        _, args, shown = self.bind(sql, specs, {"n": "42", "c": "B"})
        self.assertEqual(args[0], 42)
        self.assertIsInstance(args[1], date)
        self.assertLessEqual(args[2], args[3])
        self.assertEqual(shown["c"], "B")
        for bad in ({"n": "4x", "c": "B"}, {"n": "1", "c": "Z"}, {"n": "1"}):
            with self.assertRaises(params.ParamError, msg=bad):
                self.bind(sql, specs, bad)
        with self.assertRaises(params.ParamError):              # a range used without .start/.end
            self.bind("SELECT {{ r }}", [{"name": "r", "type": "daterange", "default": "today"}])
        with self.assertRaises(params.ParamError):
            self.bind(sql, specs, {"n": "1", "c": "A", "r": {"start": "2026-02-01", "end": "2026-01-01"}})

    def test_clean_specs_follows_the_sql(self):
        from . import params
        out = params.clean_specs([{"name": "old", "type": "number"}, {"name": "x", "type": "nope"},
                                  {"name": "bad name!"}], "SELECT {{ x }}, {{ p.start }}, {{ p.end }}")
        self.assertEqual([(s["name"], s["type"]) for s in out], [("x", "text"), ("p", "daterange")])


@override_settings(CACHES=LOCMEM)
class DataSourceTests(TestCase):
    def setUp(self):
        from .models import DataSource
        self.default = DataSource.objects.get(use_env=True)
        self.other = DataSource.objects.create(name="Analytics", host="db2", user="ro", port=3307)

    def test_password_is_encrypted_at_rest(self):
        from . import datasources
        self.other.password_encrypted = datasources.encrypt("s3cret!")
        self.other.save()
        from .models import DataSource
        stored = DataSource.objects.get(pk=self.other.pk).password_encrypted
        self.assertNotIn("s3cret", stored)
        self.assertEqual(datasources.config(DataSource.objects.get(pk=self.other.pk))["password"], "s3cret!")
        with override_settings(DATA_SOURCE_KEY="a-completely-different-key-0123456789"):
            with self.assertRaises(datasources.SourceError):
                datasources.decrypt(stored)

    def test_locations_and_fingerprints(self):
        from .models import fingerprint, location
        self.assertEqual(location(self.default.key, "sales"), "sales")             # Default: unchanged
        self.assertEqual(location(self.other.key, "sales"), f"s{self.other.pk}::sales")
        q = Query.objects.create(name="q", sql="SELECT 1", database="sales")
        self.assertEqual(q.fingerprint, fingerprint("sales", "SELECT 1"))          # old approvals stay valid
        q2 = Query.objects.create(name="q2", sql="SELECT 1", database="sales", data_source=self.other)
        self.assertNotEqual(q.fingerprint, q2.fingerprint)                         # approval doesn't carry over

    def test_switched_off_source_is_refused(self):
        from . import datasources, runner
        self.other.active = False
        self.other.save()
        with self.assertRaises(datasources.SourceError):
            datasources.resolve(self.other.key)
        with self.assertRaises(runner.QueryError):
            runner._connect(f"{self.other.key}::x")

    def test_apis_use_the_chosen_source(self):
        from . import runner
        u = _person("ana@careers360.com", role="Analysts")
        self.client.force_login(u)
        with patch.object(runner, "list_databases", return_value=["sales"]) as dbs:
            self.client.get(f"/api/databases/?source={self.other.key}")
            self.assertEqual(dbs.call_args.kwargs["source"], self.other.key)
        with patch.object(runner, "run", return_value=dict(RESULT)) as run, \
             patch("dash.analyzer.analyze", side_effect=fake_analyze):
            r = self.client.post("/api/run/", {"sql": "SELECT 1", "database": "sales", "source": self.other.key},
                                 content_type="application/json")
            self.assertEqual(r.status_code, 200, r.content)
            self.assertEqual(run.call_args.args[1], f"{self.other.key}::sales")
        self.assertEqual(QueryRun.objects.get().database, f"{self.other.key}::sales")
        r = self.client.post("/api/run/", {"sql": "SELECT 1", "database": "sales", "source": "s9999"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_admin_keeps_password_when_left_empty_and_logs_no_secret(self):
        from .models import AuditLog
        owner = _owner()
        self.client.force_login(owner)
        r = self.client.post("/admin/dash/datasource/add/", {"name": "Replica", "host": "h", "port": 3306, "user": "ro",
                                                              "password": "pw-1", "default_database": "",
                                                              "allowed_databases": "", "active": "on"})
        self.assertEqual(r.status_code, 302, r.content.decode()[:500])
        from .models import DataSource
        from . import datasources
        src = DataSource.objects.get(name="Replica")
        self.client.post(f"/admin/dash/datasource/{src.pk}/change/", {"name": "Replica", "host": "h", "port": 3306,
                                                                     "user": "ro", "password": "",
                                                                     "default_database": "sales",
                                                                     "allowed_databases": "", "active": "on"})
        src.refresh_from_db()
        self.assertEqual((src.default_database, datasources.decrypt(src.password_encrypted)), ("sales", "pw-1"))
        self.assertNotIn("pw-1", json.dumps(list(AuditLog.objects.values_list("changes", flat=True))))
        self.assertEqual(self.client.get(f"/admin/dash/datasource/{self.default.pk}/delete/").status_code, 403)


@override_settings(CACHES=LOCMEM)
class CancelAndParamViewTests(TestCase):
    def setUp(self):
        self.ana = _person("ana@careers360.com", role="Analysts")
        self.bea = _person("bea@careers360.com", role="Analysts")

    def test_only_the_runner_or_an_admin_can_cancel(self):
        from django.core.cache import cache
        from . import runner
        cache.set("sd:running:r1", {"thread": 77, "source": "", "user": self.ana.pk}, 60)
        with patch.object(runner, "kill", return_value=True) as kill:
            self.assertFalse(runner.cancel("r1", self.bea))
            kill.assert_not_called()
            self.assertTrue(runner.cancel("r1", self.ana))
            kill.assert_called_once_with(77, "")
        self.assertFalse(runner.cancel("unknown", self.ana))
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post("/api/run/cancel/", {"run_id": "gone"}, content_type="application/json").status_code, 404)

    def test_cancelled_query_says_so(self):
        import pymysql
        from django.core.cache import cache
        from . import runner
        conn, cur = FakeConn(), FakeCursor([["x"]], [])
        cur.execute = lambda *a, **k: (_ for _ in ()).throw(pymysql.err.OperationalError(1317, "interrupted"))
        cache.set("sd:cancelled:r2", 1, 60)
        with patch.object(runner, "_open", return_value=(conn, cur)), patch.object(runner, "_abort") as abort:
            with self.assertRaises(runner.QueryError) as cm:
                runner.run("SELECT 1", "db", run_id="r2", user_id=self.ana.pk)
        abort.assert_called_once()
        self.assertIn("cancelled", str(cm.exception))
        self.assertIsNone(cache.get("sd:running:r2"))

    def test_editor_and_saved_runs_bind_parameters(self):
        from . import runner
        self.client.force_login(self.ana)
        with patch.object(runner, "run", return_value=dict(RESULT)) as run, \
             patch("dash.analyzer.analyze", side_effect=fake_analyze):
            r = self.client.post("/api/run/", {"sql": "SELECT * FROM t WHERE c = {{ c }}", "database": "db",
                                               "param_specs": [{"name": "c", "type": "text"}],
                                               "params": {"c": "x'--"}}, content_type="application/json")
            self.assertEqual(r.status_code, 200, r.content)
            self.assertEqual(run.call_args.args[0], "SELECT * FROM t WHERE c = %s")
            self.assertEqual(run.call_args.kwargs["args"], ["x'--"])
            r = self.client.post("/api/run/", {"sql": "SELECT {{ c }}", "database": "db"}, content_type="application/json")
            self.assertEqual((r.status_code, r.json()["code"]), (400, "params"))      # no value, no default
            q = Query.objects.create(name="p", owner=self.ana, sql="SELECT {{ n }}", database="db",
                                     params=[{"name": "n", "type": "number", "default": "5"}])
            self.client.get(f"/api/query/{q.pk}/")
            self.assertEqual(run.call_args.kwargs["args"], [5])                          # the default
            self.client.get(f"/api/query/{q.pk}/?p=" + json.dumps({"n": "7"}))
            self.assertEqual(run.call_args.kwargs["args"], [7])                          # its own cache entry
        self.assertEqual(QueryRun.objects.filter(params={"c": "x'--"}).count(), 1)

    def test_saving_keeps_parameter_definitions_for_the_sql(self):
        self.client.force_login(self.ana)
        r = self.client.post("/query/new/", {"name": "p", "sql": "SELECT {{ city }}", "database": "",
                                             "params": json.dumps([{"name": "city", "type": "dropdown",
                                                                    "options": ["Delhi", "Pune"], "default": "Pune"},
                                                                   {"name": "gone", "type": "text"}]),
                                             "chart": "table"}, HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 302)
        q = Query.objects.get(name="p")
        self.assertEqual(q.params, [{"name": "city", "type": "dropdown", "label": "", "options": ["Delhi", "Pune"],
                                     "default": "Pune"}])



class ParamSecurityTests(TestCase):
    def test_no_parameter_inside_backtick_names(self):
        from . import params
        for sql in ("SELECT `{{ col }}` FROM t", "SELECT * FROM `t{{ x }}`"):
            with self.assertRaises(params.ParamError, msg=sql):
                params.bind(sql, [], {"col": "a` FROM secret -- ", "x": "1"})
        sql, args, _ = params.bind("SELECT `my col` FROM t WHERE a = {{ a }}", [], {"a": "1"})
        self.assertEqual((sql, args), ("SELECT `my col` FROM t WHERE a = %s", ["1"]))


@override_settings(CACHES=LOCMEM)
class DataSourcePasswordTests(TestCase):
    def test_moving_a_source_needs_the_password_again(self):
        from . import datasources
        from .models import DataSource
        src = DataSource.objects.create(name="R", host="good-host", user="ro", password_encrypted=datasources.encrypt("pw"))
        self.client.force_login(_owner())
        base = {"name": "R", "port": 3306, "user": "ro", "default_database": "", "allowed_databases": "", "active": "on"}
        r = self.client.post(f"/admin/dash/datasource/{src.pk}/change/", {**base, "host": "evil-host", "password": ""})
        self.assertEqual(r.status_code, 200)                       # refused: form shown again
        src.refresh_from_db()
        self.assertEqual(src.host, "good-host")
        r = self.client.post(f"/admin/dash/datasource/{src.pk}/change/", {**base, "host": "new-host", "password": "pw2"})
        self.assertEqual(r.status_code, 302)
        src.refresh_from_db()
        self.assertEqual((src.host, datasources.decrypt(src.password_encrypted)), ("new-host", "pw2"))
        r = self.client.post(f"/admin/dash/datasource/{src.pk}/change/", {**base, "host": "new-host", "password": "",
                                                                         "default_database": "sales"})
        self.assertEqual(r.status_code, 302)                       # other edits keep the password


# ================================================================ versions, fork, archive, favorites, tags, snippets, format, search
@override_settings(CACHES=LOCMEM)
class QueryFeatureTests(TestCase):
    def setUp(self):
        self.ana = _person("ana@careers360.com", role="Analysts")
        self.bea = _person("bea@careers360.com", role="Analysts")
        self.viewer = _person("vee@careers360.com", role="Viewers")
        self.client.force_login(self.ana)

    def save(self, pk=None, **data):
        base = {"name": "Q", "sql": "SELECT 1", "chart": "table", "database": "", "tags": ""}
        base.update(data)
        with patch("dash.analyzer.analyze", side_effect=fake_analyze):
            r = self.client.post(f"/query/{pk}/" if pk else "/query/new/", base, HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 302, r.content.decode()[:300])
        return Query.objects.get(pk=pk) if pk else Query.objects.order_by("-id").first()

    def test_versions_and_restore(self):
        from .models import QueryVersion
        q = self.save(name="Signups", sql="SELECT 1")
        self.save(q.pk, name="Signups", sql="SELECT 2")
        self.save(q.pk, name="Signups", sql="SELECT 2")                      # no change -> no new version
        self.save(q.pk, name="Signups daily", sql="SELECT 2")
        self.assertEqual(list(q.versions.values_list("number", flat=True)), [3, 2, 1])
        page = self.client.get(f"/query/{q.pk}/versions/?a=1&b=2").content.decode()
        self.assertIn('class="del">SELECT 1', page)
        self.assertIn('class="add">SELECT 2', page)
        with patch("dash.analyzer.analyze", side_effect=fake_analyze):
            self.client.post(f"/query/{q.pk}/versions/1/restore/")
        q.refresh_from_db()
        self.assertEqual((q.sql, q.name), ("SELECT 1", "Signups"))
        v4 = q.versions.first()
        self.assertEqual((v4.number, v4.note), (4, "restored version 1"))
        self.client.force_login(self.bea)                                      # not the owner
        self.assertEqual(self.client.post(f"/query/{q.pk}/versions/2/restore/").status_code, 403)
        with self.assertRaises(LogProtected):
            QueryVersion.objects.all().delete()

    def test_fork(self):
        q = self.save(name="Original", sql="SELECT 7", tags="sales, KPI")
        self.client.force_login(self.bea)
        with patch("dash.analyzer.analyze", side_effect=fake_analyze):
            r = self.client.post(f"/query/{q.pk}/fork/")
        copy = Query.objects.exclude(pk=q.pk).get()
        self.assertEqual((copy.name, copy.owner, copy.status, copy.sql), ("Copy of Original", self.bea, Query.DRAFT, "SELECT 7"))
        self.assertEqual(sorted(copy.tags.values_list("name", flat=True)), ["kpi", "sales"])
        self.assertTrue(AuditLog.objects.filter(action="query.fork").exists())
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(f"/query/{q.pk}/fork/").status_code, 403)

    def test_archive_and_restore(self):
        from . import dashboards
        q = self.save(name="Old one")
        board = Dashboard.objects.create(name="B", owner=self.ana, published=True)
        dashboards.add_widget(board, q)
        self.client.force_login(self.bea)
        self.assertEqual(self.client.post(f"/query/{q.pk}/archive/").status_code, 403)
        mine = Query.objects.create(name="Viewer's old query", sql="SELECT 1", owner=self.viewer)  # demoted owner
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(f"/query/{mine.pk}/archive/").status_code, 403)
        self.client.force_login(self.ana)
        self.client.post(f"/query/{q.pk}/archive/")
        q.refresh_from_db()
        self.assertIsNotNone(q.archived_at)
        self.assertEqual(self.client.get(f"/api/query/{q.pk}/").status_code, 410)
        self.assertContains(self.client.get(f"/dashboards/{board.pk}/"), "This query is archived")
        self.assertNotContains(self.client.get("/queries/"), "<b>Old one</b>")
        self.client.post(f"/query/{q.pk}/archive/", {"restore": "1"})
        q.refresh_from_db()
        self.assertIsNone(q.archived_at)
        self.assertTrue(AuditLog.objects.filter(action="query.archive").exists()
                        and AuditLog.objects.filter(action="query.restore").exists())
        # archived dashboards: only people who can edit them can open them
        self.client.post(f"/dashboards/{board.pk}/archive/")
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(f"/dashboards/{board.pk}/").status_code, 404)

    def test_favorites_and_tags(self):
        q = self.save(name="Fav me", tags="Weekly ,sales")
        other = self.save(name="Not fav")
        r = self.client.post("/api/favorite/", {"kind": "query", "id": q.pk}, content_type="application/json")
        self.assertEqual(r.json(), {"ok": True, "favorite": True})
        page = self.client.get("/queries/?scope=fav").content.decode()
        self.assertIn("<b>Fav me</b>", page)
        self.assertNotIn("<b>Not fav</b>", page)
        self.assertIn("<b>Fav me</b>", self.client.get("/queries/?tag=weekly").content.decode())
        self.assertNotIn("<b>Not fav</b>", self.client.get("/queries/?tag=weekly").content.decode())
        r = self.client.post("/api/favorite/", {"kind": "query", "id": q.pk}, content_type="application/json")
        self.assertFalse(r.json()["favorite"])
        draft = Dashboard.objects.create(name="Secret", owner=self.bea)          # not visible to ana
        r = self.client.post("/api/favorite/", {"kind": "dashboard", "id": draft.pk}, content_type="application/json")
        self.assertEqual(r.status_code, 404)

    def test_snippets(self):
        r = self.client.post("/snippets/", {"trigger": "last_week", "description": "7 days",
                                            "sql": "created_at >= CURDATE() - INTERVAL 7 DAY"})
        self.assertEqual(r.status_code, 302)
        from .models import Snippet
        s = Snippet.objects.get()
        self.assertEqual(self.client.get("/api/snippets/").json()[0]["trigger"], "last_week")
        self.client.force_login(self.bea)
        self.assertEqual(self.client.get(f"/snippets/{s.pk}/").status_code, 403)
        self.assertEqual(self.client.post(f"/snippets/{s.pk}/", {"delete": "1"}).status_code, 403)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get("/api/snippets/").status_code, 403)

    def test_format_keeps_parameters_and_comments(self):
        r = self.client.post("/api/format/", {"sql": "select a,b from t -- note\nwhere c = {{ city }} and d>1"},
                             content_type="application/json")
        out = r.json()["sql"]
        self.assertIn("SELECT", out)
        self.assertIn("{{ city }}", out)
        self.assertIn("-- note", out)
        self.assertIn("WHERE", out)

    def test_search_respects_permissions_and_archive(self):
        from . import runner
        self.save(name="Revenue by city")
        gone = self.save(name="Revenue old")
        from django.utils import timezone
        gone.archived_at = timezone.now()
        gone.save(update_fields=["archived_at"])
        Dashboard.objects.create(name="Revenue board", owner=self.bea)              # bea's draft
        Dashboard.objects.create(name="Revenue public", owner=self.bea, published=True)
        with patch.object(runner, "schema", return_value={"revenue_daily": ["d"], "users": ["id"]}), \
             patch.object(runner, "list_databases", return_value=["sales"]):
            r = self.client.get("/api/search/?q=revenue&db=sales").json()
            hidden = self.client.get("/api/search/?q=revenue&db=payroll").json()      # not an allowed database
        self.assertEqual(hidden["tables"], [])
        self.assertEqual([q["name"] for q in r["queries"]], ["Revenue by city"])
        self.assertEqual([d["name"] for d in r["dashboards"]], ["Revenue public"])
        self.assertEqual([t["name"] for t in r["tables"]], ["revenue_daily"])
        self.client.force_login(self.viewer)
        r = self.client.get("/api/search/?q=revenue&db=sales").json()
        self.assertEqual(r["tables"], [])
        self.assertEqual(r["snippets"], [])


# ================================================================ scheduler, stored results, alerts
@override_settings(CACHES=LOCMEM, TIME_ZONE="Asia/Kolkata")
class SchedulerTests(TestCase):
    def setUp(self):
        self.ana = _person("ana@careers360.com", role="Analysts")

    def test_next_run_times(self):
        from datetime import datetime, time as dtime
        from zoneinfo import ZoneInfo
        from . import scheduler
        tz = ZoneInfo("Asia/Kolkata")
        at = datetime(2026, 12, 3, 10, 7, tzinfo=tz)                       # a Thursday
        self.assertEqual(scheduler.next_run("15m", after=at).astimezone(tz).strftime("%H:%M"), "10:15")
        self.assertEqual(scheduler.next_run("1h", after=at).astimezone(tz).strftime("%H:%M"), "11:00")
        self.assertEqual(scheduler.next_run("daily", dtime(9, 0), after=at).astimezone(tz).strftime("%d %H:%M"), "04 09:00")
        self.assertEqual(scheduler.next_run("daily", dtime(11, 30), after=at).astimezone(tz).strftime("%d %H:%M"), "03 11:30")
        self.assertEqual(scheduler.next_run("weekly", dtime(8, 0), 0, after=at).astimezone(tz).strftime("%a %d"), "Mon 07")
        self.assertIsNone(scheduler.next_run("", after=at))

    def test_claim_moves_jobs_forward_once(self):
        from datetime import timedelta
        from django.utils import timezone
        from . import scheduler
        due = Query.objects.create(name="due", sql="SELECT 1", schedule="15m", next_run_at=timezone.now())
        Query.objects.create(name="later", sql="SELECT 1", schedule="1h", next_run_at=timezone.now() + timedelta(hours=1))
        Query.objects.create(name="archived", sql="SELECT 1", schedule="15m", next_run_at=timezone.now(),
                             archived_at=timezone.now())
        self.assertEqual(scheduler.claim(), [("query", due.pk)])
        due.refresh_from_db()
        self.assertGreater(due.next_run_at, timezone.now())
        self.assertEqual(scheduler.claim(), [])                              # claimed: nobody runs it twice

    def test_refresh_stores_result_and_respects_approval(self):
        from . import runner, scheduler
        from .models import QueryResult
        q = Query.objects.create(name="light", sql="SELECT 1", owner=self.ana, schedule="15m")
        with patch.object(runner, "run", return_value=dict(RESULT)), \
             patch("dash.analyzer.analyze", side_effect=fake_analyze):
            ok, _ = scheduler.refresh_query(q.pk)
        self.assertTrue(ok)
        self.assertEqual(QueryResult.objects.get(query=q).row_count, 1)
        self.assertEqual(QueryRun.objects.get(query=q).source, "scheduler")
        heavy = Query.objects.create(name="heavy", sql="SELECT * FROM big", owner=self.ana, schedule="15m")
        with patch.object(runner, "run") as run, patch("dash.analyzer.analyze", side_effect=fake_analyze):
            ok, msg = scheduler.refresh_query(heavy.pk)
            run.assert_not_called()                                           # never runs unapproved
        heavy.refresh_from_db()
        self.assertFalse(ok)
        self.assertIn("waiting for approval", heavy.schedule_error)
        p = Query.objects.create(name="params", sql="SELECT {{ x }}", owner=self.ana, schedule="15m",
                                 params=[{"name": "x", "type": "text"}])
        self.assertFalse(scheduler.refresh_query(p.pk)[0])
        p.refresh_from_db()
        self.assertIn("default", p.schedule_error)

    def test_dashboards_show_the_stored_result(self):
        from . import runner, scheduler
        q = Query.objects.create(name="s", sql="SELECT 1", owner=self.ana, schedule="15m")
        with patch.object(runner, "run", return_value={**RESULT, "rows": [[42]]}), \
             patch("dash.analyzer.analyze", side_effect=fake_analyze):
            scheduler.refresh_query(q.pk)
        self.client.force_login(self.ana)
        with patch.object(runner, "run") as run, patch("dash.analyzer.analyze", side_effect=fake_analyze):
            d = self.client.get(f"/api/query/{q.pk}/").json()
            run.assert_not_called()
        self.assertEqual((d["rows"], d["stored"]), ([[42]], True))
        q.sql = "SELECT 2"                                                     # changed SQL: stored result is stale
        q.save()
        with patch.object(runner, "run", return_value=dict(RESULT)) as run, \
             patch("dash.analyzer.analyze", side_effect=fake_analyze):
            self.client.get(f"/api/query/{q.pk}/")
            run.assert_called_once()

    def test_tick_hands_jobs_to_workers(self):
        from django.utils import timezone
        from . import scheduler
        q = Query.objects.create(name="due", sql="SELECT 1", schedule="15m", next_run_at=timezone.now())

        class Inline:                                                        # run the job right here
            def submit(self, fn, *args):
                with patch.object(scheduler, "refresh_query", return_value=(True, "")) as rq, \
                     patch.object(scheduler, "connection"):
                    fn(*args)
                    rq.assert_called_once_with(q.pk)
        with patch.object(scheduler, "_pool", Inline()):
            self.assertEqual(scheduler.tick(), 1)

    def test_schedule_page_rules(self):
        self.client.force_login(self.ana)
        light = Query.objects.create(name="l", sql="SELECT 1", owner=self.ana)
        heavy = Query.objects.create(name="h", sql="SELECT * FROM big", owner=self.ana)
        with patch("dash.analyzer.analyze", side_effect=fake_analyze):
            self.client.post(f"/query/{light.pk}/schedule/", {"schedule": "daily", "time": "07:45"})
            self.client.post(f"/query/{heavy.pk}/schedule/", {"schedule": "1h"})
        light.refresh_from_db(); heavy.refresh_from_db()
        self.assertEqual((light.schedule, light.schedule_time.strftime("%H:%M")), ("daily", "07:45"))
        self.assertIsNotNone(light.next_run_at)
        self.assertEqual(heavy.schedule, "")                                  # heavy + unapproved: refused
        other = _person("bea@careers360.com", role="Analysts")
        self.client.force_login(other)
        self.assertEqual(self.client.post(f"/query/{light.pk}/schedule/", {"schedule": ""}).status_code, 403)


@override_settings(CACHES=LOCMEM)
class AlertTests(TestCase):
    def setUp(self):
        from .models import Alert
        self.ana = _person("ana@careers360.com", role="Analysts")
        self.q = Query.objects.create(name="signups", sql="SELECT 1", owner=self.ana, schedule="1h")
        self.alert = Alert.objects.create(name="Low signups", query=self.q, column="n", op="lt", value="10",
                                          emails="ops@careers360.com", owner=self.ana)

    def data(self, n):
        return {"columns": ["n"], "rows": [[n]]}

    def test_conditions(self):
        from . import alerts
        from .models import Alert
        a = Alert(column="n", op="gt", value="5")
        self.assertEqual(alerts.evaluate(a, self.data(6))[0], "triggered")
        self.assertEqual(alerts.evaluate(a, self.data(5))[0], "ok")
        self.assertEqual(alerts.evaluate(Alert(column="n", op="eq", value="abc"), self.data("abc"))[0], "triggered")
        self.assertEqual(alerts.evaluate(Alert(op="no_rows"), {"columns": ["n"], "rows": []})[0], "triggered")
        self.assertEqual(alerts.evaluate(Alert(column="missing", op="gt", value="1"), self.data(3))[0], "unknown")
        ch = Alert(column="n", op="changed", last_value="3")
        self.assertEqual(alerts.evaluate(ch, self.data(3))[0], "ok")
        self.assertEqual(alerts.evaluate(ch, self.data(4))[0], "triggered")

    def test_notifies_on_change_only(self):
        from django.core import mail
        from . import alerts
        from .models import Alert, AlertEvent
        alerts.check(Alert.objects.get(pk=self.alert.pk), self.data(3))      # triggered -> email
        alerts.check(Alert.objects.get(pk=self.alert.pk), self.data(2))      # still triggered -> quiet
        alerts.check(Alert.objects.get(pk=self.alert.pk), self.data(50))     # back to normal -> email
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("TRIGGERED", mail.outbox[0].subject)
        self.assertIn("back to normal", mail.outbox[1].subject)
        self.assertEqual(list(AlertEvent.objects.order_by("id").values_list("state", flat=True)), ["triggered", "ok"])
        Alert.objects.filter(pk=self.alert.pk).update(notify="each")
        alerts.check(Alert.objects.get(pk=self.alert.pk), self.data(1))
        alerts.check(Alert.objects.get(pk=self.alert.pk), self.data(1))
        self.assertEqual(len(mail.outbox), 4)

    def test_slack_only_to_slack_and_retry(self):
        from . import alerts
        with self.assertRaises(alerts.AlertSetupError):
            alerts.parse_slack("http://169.254.169.254/latest/meta-data")
        self.alert.slack_urls = "https://hooks.slack.com/services/T/B/x"
        self.alert.emails = ""
        resp = type("R", (), {"status_code": 500})()
        with patch("dash.alerts.requests.post", return_value=resp) as post:
            out = alerts.send(self.alert, "hello")
        self.assertEqual(post.call_count, 2)                                  # one retry on a server error
        self.assertEqual(out, {"slack1": "failed: HTTP 500"})

    def test_alert_page(self):
        self.client.force_login(self.ana)
        base = {"name": "A", "query": self.q.pk, "column": "n", "op": "gt", "value": "1", "notify": "once",
                "rearm_minutes": 0, "emails": "", "slack_urls": "", "active": "on"}
        self.assertEqual(self.client.post("/alerts/", base).status_code, 200)                     # no recipient
        self.assertEqual(self.client.post("/alerts/", {**base, "slack_urls": "https://evil.example/x"}).status_code, 200)
        r = self.client.post("/alerts/", {**base, "emails": "a@careers360.com"})
        self.assertEqual(r.status_code, 302)
        from .models import Alert
        a = Alert.objects.get(name="A")
        from django.core import mail
        self.client.post(f"/alerts/{a.pk}/", {"action": "test"})
        self.assertIn("Test from Simple Dash", mail.outbox[-1].body)
        self.client.force_login(_person("bea@careers360.com", role="Analysts"))
        self.assertEqual(self.client.get(f"/alerts/{a.pk}/").status_code, 403)

    def test_failed_query_makes_alerts_unknown_once(self):
        from . import alerts
        from .models import Alert, AlertEvent
        Alert.objects.filter(pk=self.alert.pk).update(state="ok")
        alerts.check_failed(self.q, "boom")
        alerts.check_failed(self.q, "boom")
        self.assertEqual(Alert.objects.get(pk=self.alert.pk).state, "unknown")
        self.assertEqual(AlertEvent.objects.count(), 1)


# ================================================================ charts, text widgets, dashboard filters, embeds
from .models import Widget  # noqa: E402
@override_settings(CACHES=LOCMEM)
class DashboardPhase7Tests(TestCase):
    def setUp(self):
        self.ana = _person("ana@careers360.com", role="Analysts")
        self.viewer = _person("vee@careers360.com", role="Viewers")
        self.q = Query.objects.create(name="By city", owner=self.ana, sql="SELECT {{ city }}, {{ p.start }}, {{ p.end }}",
                                      params=[{"name": "city", "type": "dropdown", "options": ["Delhi", "Pune"]},
                                              {"name": "p", "type": "daterange", "default": "last_7_days"}],
                                      chart="pivot", x_col="city", y_col="n", group_col="month")
        self.board = Dashboard.objects.create(name="Ops", owner=self.ana, published=True)
        from . import dashboards
        dashboards.add_widget(self.board, self.q)
        self.client.force_login(self.ana)

    def test_markdown_is_sanitised(self):
        from .markup import markdown_html
        html = markdown_html("**hi** <script>x()</script> [bad](javascript:alert(1)) <img src=x onerror=alert(1)> [ok](https://a.b)")
        self.assertIn("<strong>hi</strong>", html)
        for bad in ("<script", "javascript:", "onerror", "<img"):
            self.assertNotIn(bad, html)
        self.assertIn('rel="noopener noreferrer"', html)

    def test_text_widgets(self):
        r = self.client.post(f"/dashboards/{self.board.pk}/widgets/add/", {"kind": "text", "title": "Notes",
                                                                           "text": "## Read me\n<script>x</script>", "width": 6})
        self.assertEqual(r.status_code, 302)
        w = Widget.objects.get(kind="text")
        page = self.client.get(f"/dashboards/{self.board.pk}/").content.decode()
        self.assertIn("<h2>Read me</h2>", page)
        self.assertNotIn("<script>x</script>", page)
        self.client.post(f"/dashboards/{self.board.pk}/widgets/{w.pk}/", {f"w{w.pk}-title": "N2", f"w{w.pk}-text": "plain",
                                                                         f"w{w.pk}-width": 3})
        w.refresh_from_db()
        self.assertEqual((w.title, w.text, w.width), ("N2", "plain", 3))
        from . import scheduler
        with patch.object(scheduler, "refresh_query") as rq, patch.object(scheduler, "connection"), \
             patch.object(scheduler, "close_old_connections"):                 # (a worker thread's own connection)
            scheduler._job("board", self.board.pk)                             # text boxes have nothing to run
            rq.assert_called_once_with(self.q.pk, origin="dashboard")

    def test_filters_from_parameters(self):
        from . import dashboards
        widgets = list(self.board.widgets.all())
        self.assertEqual(sorted(c["name"] for c in dashboards.filter_choices(widgets)), ["city", "p"])
        self.client.post(f"/dashboards/{self.board.pk}/settings/", {"name": "Ops", "description": "", "auto_refresh": 0,
                                                                   "tags": "", "filter_city": "on",
                                                                   "filter_label_city": "City", "filter_bogus": "on"})
        self.board.refresh_from_db()
        self.assertEqual(self.board.filters, [{"name": "city", "label": "City"}])
        page = self.client.get(f"/dashboards/{self.board.pk}/").content.decode()
        self.assertIn('id="filterBar"', page)
        self.assertIn('<option>Pune</option>', page)
        self.assertIn('data-params="city,p"', page)

    def test_chart_settings_save(self):
        self.q.refresh_from_db()
        self.assertEqual((self.q.chart, self.q.group_col), ("pivot", "month"))
        self.assertIn(("counter", "Counter (with change)"), Query.CHARTS)

    @override_settings(EMBED_ALLOWED_ORIGINS=["https://intranet.careers360.com"])
    def test_embed_framing_and_access(self):
        w = Widget.objects.get(query=self.q)
        r = self.client.get(f"/embed/w/{w.pk}/")
        self.assertIn("frame-ancestors 'self' https://intranet.careers360.com", r["Content-Security-Policy"])
        self.assertNotIn("X-Frame-Options", r)
        self.assertContains(r, 'id="out"')
        anon = self.client_class()
        r = anon.get(f"/embed/w/{w.pk}/")
        self.assertContains(r, 'id="embedLogin"')
        self.assertNotContains(r, "By city")                                    # no title leaks to strangers
        draft = Dashboard.objects.create(name="Private", owner=self.ana)
        from . import dashboards
        hidden = dashboards.add_widget(draft, self.q)
        self.client.force_login(self.viewer)
        r = self.client.get(f"/embed/w/{hidden.pk}/")
        self.assertContains(r, "isn't available to you")
        self.assertNotContains(r, "By city")
        self.assertEqual(self.client.get("/queries/")["X-Frame-Options"], "DENY")   # everything else: no framing

    def test_embed_without_allowed_origins_cannot_be_framed(self):
        w = Widget.objects.get(query=self.q)
        r = self.client.get(f"/embed/w/{w.pk}/")
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])


# ================================================================ security review round 2
@override_settings(CACHES=LOCMEM)
class SecurityHardeningTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.ana = _person("ana@careers360.com", role="Analysts")

    # ---- SQL rules
    def test_sql_tricks_are_refused(self):
        for sql in ["SELECT `sleep`(1)", "SELECT `get_lock`('x', 0)", "SELECT `load_file`('/etc/passwd')",
                    "SELECT wait_for_executed_gtid_set('x', 10)",
                    "SHOW DATABASES WHERE (SELECT COUNT(*) FROM t) >= 0", "SHOW FULL PROCESSLIST",
                    "SELECT * FROM information_schema.processlist", "EXPLAIN FOR CONNECTION 5",
                    "SHOW ENGINE INNODB STATUS", "SHOW GRANTS", "WITH a AS (SELECT 1) DELETE FROM t"]:
            with self.subTest(sql=sql), self.assertRaises(QueryError):
                check_sql(sql)
        for sql in ["SHOW TABLES", "SHOW FULL TABLES LIKE 'a%'", "SHOW COLUMNS FROM t", "SHOW CREATE TABLE t",
                    "SELECT sleep_minutes FROM t", "WITH a AS (SELECT REPLACE(n, 'a', 'b') AS n FROM t) SELECT * FROM a"]:
            with self.subTest(sql=sql):
                check_sql(sql)

    # ---- cost estimate
    def test_dependent_subqueries_count_once_per_row(self):
        from .analyzer import parse_plan
        scan = lambda alias: {"access_type": "table", "estimated_rows": 200000.0, "table_name": "big", "alias": alias,
                              "operation": f"Table scan on {alias}"}
        sub = {"subquery": True, "dependent": True, "access_type": "aggregate", "estimated_rows": 1.0,
               "operation": "Aggregate", "inputs": [scan("h")]}
        v2_where = {"query_plan": {"access_type": "filter", "estimated_rows": 200000.0, "operation": "Filter",
                                   "inputs": [scan("t"), sub]}}
        v2_select = {"query_plan": dict(scan("t"), inputs_from_select_list=[dict(sub, subquery_location="projection")])}
        v1 = {"query_block": {"table": {"table_name": "t", "access_type": "ALL", "rows_examined_per_scan": 200000,
                                        "rows_produced_per_join": 200000},
                              "select_list_subqueries": [{"dependent": True, "query_block": {"table": {
                                  "table_name": "b", "access_type": "ALL", "rows_examined_per_scan": 200000,
                                  "rows_produced_per_join": 6000}}}]}}
        for plan in (v2_where, v2_select, v1):
            self.assertGreater(parse_plan(plan, "SELECT 1")["examined"], 10**10)

    def test_old_plan_format_gives_no_limit_credit_when_filtered(self):
        from .analyzer import parse_plan
        from .runner import _mask
        plan = {"query_block": {"table": {"table_name": "big", "access_type": "ALL", "rows_examined_per_scan": 5_000_000,
                                          "rows_produced_per_join": 50}}}
        tricky = "SELECT * FROM big WHERE rare = 42 AND 1 = (SELECT 1 from dual) LIMIT 10"
        self.assertEqual(parse_plan(plan, _mask(tricky))["examined"], 5_000_000)
        self.assertTrue(parse_plan(plan, _mask("SELECT id FROM big LIMIT 10"))["early_stop"])

    # ---- approvals
    @patch("dash.analyzer.analyze")
    def test_approval_covers_values_only_up_to_what_was_approved(self, analyze):
        from . import approvals
        q = Query.objects.create(name="q", sql="SELECT * FROM big", owner=self.ana, status=Query.APPROVED,
                                 approved_level="slow")
        q.approved_hash = q.fingerprint
        q.save()
        analyze.return_value = {"level": "slow", "label": "", "findings": [], "tables": []}
        self.assertEqual(approvals.gate(self.ana, q.sql, q.location)[0], approvals.OK)
        analyze.return_value = {"level": "choke", "label": "", "findings": [], "tables": []}   # e.g. "all years"
        self.assertEqual(approvals.gate(self.ana, q.sql, q.location)[0], approvals.NEEDS_APPROVAL)
        q.approved_level, q.archived_at = "choke", timezone.now()                               # archived: no longer counts
        q.save()
        self.assertEqual(approvals.gate(self.ana, q.sql, q.location)[0], approvals.NEEDS_APPROVAL)

    @patch("dash.analyzer.analyze")
    def test_approval_scope_fails_closed(self, analyze):
        from . import approvals
        q = Query.objects.create(name="q", sql="SELECT * FROM big", owner=self.ana, status=Query.APPROVED)
        q.approved_hash = q.fingerprint
        q.save()                                                       # no approved level recorded
        analyze.return_value = {"level": "slow", "label": "", "findings": [], "tables": []}
        self.assertEqual(approvals.gate(self.ana, q.sql, q.location)[0], approvals.NEEDS_APPROVAL)

    def test_approving_records_the_level_checked_now(self):
        from . import approvals
        approver = _person("app@careers360.com", role="Approvers")
        q = Query.objects.create(name="q", sql="SELECT * FROM big", owner=self.ana, health_level="slow")
        with patch("dash.analyzer.analyze", side_effect=fake_analyze):
            approvals.request_approval(q, self.ana)
            approvals.decide(q, approver, "approve", seen_hash=q.fingerprint)
        q.refresh_from_db()
        self.assertEqual((q.status, q.approved_level), (Query.APPROVED, "choke"))   # fresh check, not the old "slow"

    def test_parameters_need_defaults_before_approval(self):
        from . import approvals
        q = Query.objects.create(name="p", sql="SELECT * FROM big WHERE city = {{ city }}", owner=self.ana,
                                 params=[{"name": "city", "type": "text"}])
        with patch("dash.analyzer.analyze", side_effect=fake_analyze), self.assertRaises(approvals.ApprovalError):
            approvals.request_approval(q, self.ana)

    @override_settings(RUN_CONCURRENCY=1)
    def test_too_many_runs_at_once_are_refused(self):
        from . import views
        held = views._run_slot(self.ana)
        self.client.force_login(self.ana)
        with patch("dash.analyzer.analyze", side_effect=fake_analyze):
            r = self.client.post("/api/run/", {"sql": "SELECT 1", "database": "counselqueue"}, content_type="application/json")
        self.assertEqual(r.status_code, 429)
        held()
        self.assertIsNotNone(views._run_slot(self.ana))

    # ---- alerts
    @override_settings(SSO_ALLOWED_DOMAINS=["careers360.com"])
    def test_alert_recipients_and_slack_text(self):
        from . import alerts
        self.assertEqual(alerts.parse_emails("a@careers360.com"), ["a@careers360.com"])
        with self.assertRaises(alerts.AlertSetupError):
            alerts.parse_emails("a@careers360.com, x@gmail.com")
        self.assertEqual(alerts.slack_text("<!channel> <https://evil|x> & co"),
                         "&lt;!channel&gt; &lt;https://evil|x&gt; &amp; co")

    def test_alerts_of_turned_off_people_stop(self):
        from . import alerts
        from .models import Alert
        q = Query.objects.create(name="q", sql="SELECT 1", owner=self.ana)
        a = Alert.objects.create(name="a", query=q, op="gt", value="0", emails="x@careers360.com", owner=self.ana)
        self.assertTrue(alerts.owner_ok(a))
        self.ana.groups.set([Group.objects.get(name="Viewers")])
        a = Alert.objects.get(pk=a.pk)
        self.assertFalse(alerts.owner_ok(a))
        with patch.object(alerts, "check") as check:
            alerts.check_all(q, {"columns": ["x"], "rows": [[5]]})
        check.assert_not_called()

    def test_only_admins_set_slack_webhooks_and_test_sends_are_limited(self):
        from .feature_views import AlertForm
        self.assertTrue(AlertForm(user=self.ana).fields["slack_urls"].disabled)
        self.assertFalse(AlertForm(user=_person("adm@careers360.com", role="Admins", is_staff=True)).fields["slack_urls"].disabled)
        from .models import Alert
        q = Query.objects.create(name="q", sql="SELECT 1", owner=self.ana)
        a = Alert.objects.create(name="a", query=q, op="gt", value="0", emails="x@careers360.com", owner=self.ana)
        self.client.force_login(self.ana)
        with patch("dash.alerts.send", return_value={"email": "sent"}) as send:
            self.client.post(f"/alerts/{a.pk}/", {"action": "test"})
            self.client.post(f"/alerts/{a.pk}/", {"action": "test"})          # within a minute: refused
        self.assertEqual(send.call_count, 1)

    # ---- logs and admin
    def test_logs_refuse_bulk_edits(self):
        from .models import AuditLog, LogProtected
        AuditLog.objects.create(action="x")
        with self.assertRaises(LogProtected):
            AuditLog.objects.update(action="y")
        with self.assertRaises(LogProtected):
            AuditLog.objects.bulk_update(list(AuditLog.objects.all()), ["action"])
        QueryReview.objects.filter(pk=0).update(analysis_id=None)      # the one allowed link

    def test_only_the_owner_hard_deletes_in_admin(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory
        from .admin import QueryAdmin
        req = RequestFactory().get("/")
        req.user = _person("adm@careers360.com", role="Admins", is_staff=True)
        self.assertFalse(QueryAdmin(Query, site).has_delete_permission(req))

    # ---- web and settings
    def test_csp_has_a_nonce_and_no_unsafe_inline_scripts(self):
        self.client.force_login(self.ana)
        r = self.client.get("/queries/")
        csp = r["Content-Security-Policy"]
        script_src = next(p for p in csp.split("; ") if p.startswith("script-src"))
        self.assertNotIn("unsafe-inline", script_src)
        nonce = script_src.split("'nonce-")[1].rstrip("'")
        self.assertContains(r, f'<script nonce="{nonce}">')
        self.assertNotEqual(nonce, self.client.get("/queries/")["Content-Security-Policy"].split("'nonce-")[1])

    def test_decide_never_redirects_to_another_site(self):
        from .views import _local_next
        self.assertEqual(_local_next("/approvals/"), "/approvals/")
        for bad in ["https://evil.com", "//evil.com", "/\\evil.com", ""]:
            self.assertEqual(_local_next(bad), "")

    def test_settings_checks(self):
        import settings as s
        from django.core.exceptions import ImproperlyConfigured
        self.assertEqual(s.check_embed_origins(["https://intranet.careers360.com", "http://localhost:8001"]), [])
        for bad in ["*", "https:", "https://a.com; script-src *", "https://a.com/path"]:
            self.assertTrue(s.check_embed_origins([bad]), bad)
        args = dict(production=False, debug=False, secret_key="dev-only-change-me", app_db_mysql=False,
                    redis_url="", data_source_key="")
        self.assertTrue(s.check_production(**args))                           # DEBUG=0 anywhere: real secret
        self.assertIn("'*'", " ".join(s.check_production(**dict(args, production=True), allowed_hosts=["*"])))
        with patch.dict("os.environ", {"SD_TEST_BOOL": "y"}), self.assertRaises(ImproperlyConfigured):
            s.env_bool("SD_TEST_BOOL")

    def test_error_reports_hide_cookies_and_variables(self):
        from django.test import RequestFactory
        from .security import SafeErrorReportFilter
        req = RequestFactory().get("/", HTTP_COOKIE="sessionid=abc123; csrftoken=x")
        f = SafeErrorReportFilter()
        self.assertNotIn("abc123", str(f.get_safe_cookies(req)))
        self.assertEqual(f.get_traceback_frame_variables(req, None), [])
