import json

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Query, QueryRun
from .runner import QueryError, check_sql


class HistoryAndScopeTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="pw")
        self.other = User.objects.create_user("other", password="pw")
        Query.objects.create(name="mine-q", sql="SELECT 1", owner=self.me)
        Query.objects.create(name="other-q", sql="SELECT 2", owner=self.other)
        QueryRun.objects.create(user=self.me, sql="SELECT 'mine-run'")
        QueryRun.objects.create(user=self.other, sql="SELECT 'other-run'", ok=False, error="boom")
        self.client.login(username="me", password="pw")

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

    def test_new_query_owned_by_creator(self):
        self.client.post("/query/new/", {"name": "n", "sql": "SELECT 1", "chart": "table", "position": 0},
                         HTTP_HOST="localhost")
        self.assertEqual(Query.objects.get(name="n").owner, self.me)


class RowLimitTests(TestCase):
    def test_adds_limit_when_missing(self):
        from django.conf import settings
        from .runner import with_row_limit
        self.assertTrue(with_row_limit("SELECT * FROM t").endswith(f"LIMIT {settings.MAX_ROWS + 1}"))
        self.assertIn("\nLIMIT", with_row_limit("SELECT * FROM t -- trailing comment"))

    def test_keeps_existing_limit_and_non_select(self):
        from .runner import with_row_limit
        for sql in ["SELECT * FROM t LIMIT 10", "SELECT * FROM t LIMIT 5, 10",
                    "SELECT * FROM t limit 10 offset 20", "SHOW TABLES", "DESCRIBE t"]:
            self.assertEqual(with_row_limit(sql), sql)


class CheckSqlTests(TestCase):
    def test_allows_select(self):
        self.assertEqual(check_sql("SELECT 1;"), "SELECT 1")

    def test_allows_with_and_comments(self):
        check_sql("-- note\nWITH a AS (SELECT 1) SELECT * FROM a")

    def test_blocks_writes(self):
        for sql in ["DELETE FROM t", "UPDATE t SET a=1", "DROP TABLE t", "INSERT INTO t VALUES (1)"]:
            with self.assertRaises(QueryError):
                check_sql(sql)

    def test_blocks_multiple_statements(self):
        with self.assertRaises(QueryError):
            check_sql("SELECT 1; DROP TABLE t")
