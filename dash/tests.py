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

    def test_cannot_delete_or_overwrite_others_query(self):
        theirs = Query.objects.get(name="other-q")
        r = self.client.post(f"/query/{theirs.pk}/delete/", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 403)
        self.client.post(f"/query/{theirs.pk}/", {"name": "hijack", "sql": "SELECT 9", "chart": "table",
                                                   "position": 0}, HTTP_HOST="localhost")
        theirs.refresh_from_db()
        self.assertEqual((theirs.name, theirs.owner), ("other-q", self.other))   # untouched
        self.assertEqual(Query.objects.get(name="hijack").owner, self.me)         # saved as my copy

    def test_owner_can_delete(self):
        mine = Query.objects.get(name="mine-q")
        self.client.post(f"/query/{mine.pk}/delete/", HTTP_HOST="localhost")
        self.assertFalse(Query.objects.filter(pk=mine.pk).exists())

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
        self.assertEqual(with_row_limit("SELECT * FROM t LIMIT 5 -- note"), "SELECT * FROM t LIMIT 5 -- note")

    def test_normal_comments_and_quotes_still_work(self):
        check_sql("SELECT 1 -- a normal comment\nFROM dual")
        check_sql("SELECT 1 # hash comment\nFROM dual")
        check_sql("SELECT 'it''s' AS quoted")

    def test_information_schema_still_allowed(self):
        check_sql("SELECT table_name FROM information_schema.tables")

    def test_blocks_multiple_statements(self):
        with self.assertRaises(QueryError):
            check_sql("SELECT 1; DROP TABLE t")
