# Simple Dash

Minimal Django app: write read-only SQL against MySQL, save it, see it as a table/bar/line/pie/number on a dashboard.

## Run
```
cd simple-dash
.venv/bin/python manage.py runserver 8001
```
Open http://localhost:8001. Log in as `admin` / `admin`, then change the password in /admin.

## Setup
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env      # then set SECRET_KEY and the MySQL settings
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
```

## Config (`.env`)
Every setting lives in `.env`, which is never committed. See `.env.example` for the full list:
- `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `TIME_ZONE`, `APP_DB_FILE`
- `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DB`
- `LIMIT_ROWS` (1000), `MAX_RESULT_ROWS` (100000), `MAX_RESULT_MB` (50), `RESULT_HINT_ROWS` (10000),
  `QUERY_TIMEOUT_MS` (30000), `SCHEMA_CACHE_SECONDS` (600), `SCHEMA_CHECK_SECONDS` (30), `RESULT_CACHE_SECONDS` (300)

Real environment variables override `.env`. Without `MYSQL_DB`, pick a database in the sidebar or write tables as `db.table`.

## Results: every row, page by page
- Nothing is cut off silently. Every row comes back and is shown like Redash: 25 rows per page
  (10–250), click a column header to sort (numbers numerically, NULLs last).
- Safety cap: results over `MAX_RESULT_ROWS` rows or `MAX_RESULT_MB` MB aren't shown at all.
  Instead you get a hint: filter or aggregate, add a `LIMIT`, or **Run with Limit 1000**.
  MySQL is stopped as soon as the cap is passed, so a huge result costs almost nothing.
- **Limit 1000** next to Run is optional and off by default (`LIMIT_ROWS`). A query's own `LIMIT` wins.
- Values are exact: big integers, long decimals, `NULL`, binary (shown as `0x…`) and Unicode.
- Duplicate column names (`SELECT a.id, b.id`) become `id`, `id_2`.

## Downloads
**⬇ Download** gives the *full* result (no row cap) as **CSV, Excel, JSON, HTML or TSV**: in the
editor (the query you last ran), on each dashboard widget, and on read-only query pages.
- Needs the **Can download query results** permission: Analysts and Approvers have it, Viewers
  don't (grant it per user or group in Admin). Heavy queries need approval first, as for running.
- Every download is logged: **History → Downloads** and Admin → Download logs (read-only).
- The file is built completely on the server and sent with its exact size, so a download either
  arrives whole or fails with a message; a partial file is never saved.
- CSV/TSV are UTF-8 with BOM (Excel shows Hindi correctly); text starting with `= + - @` gets a
  leading `'` so spreadsheets don't run it as a formula. Excel keeps real numbers and dates, stores
  15+ digit numbers as text, and lists anything it had to adjust on a **Notes** sheet.
- Limits: `DOWNLOAD_TIMEOUT_MS` (5 min), `DOWNLOAD_MAX_MB` (1024), `DOWNLOAD_CONCURRENCY` (2 at
  once per user), `DOWNLOAD_RATE_PER_HOUR` (60). A download holds one server worker while it is
  built, so run enough gunicorn workers/threads in production.

## Large databases
- Schemas are cached. A cheap check (every `SCHEMA_CHECK_SECONDS`, default 30) spots new, dropped or
  renamed tables and columns and reloads automatically; **↻** next to the database dropdown forces it now.
- The sidebar lists up to 200 tables at a time (filter to find more).
- Dashboard results are cached for `RESULT_CACHE_SECONDS`; use **↻** on a card to refresh it.

## Safety
- Only one statement per run: SELECT, WITH, SHOW, DESCRIBE or EXPLAIN.
- Each run is a read-only transaction with a server-side timeout and a size cap.
- `EXPLAIN ANALYZE` is refused: it runs the whole query (use 🩺 Check health for an estimate).
- Outside local testing, use a MySQL user that only has SELECT.

## Tests
`.venv/bin/python manage.py test`

`test-queries.sql` has sample queries for `counselqueue`, from fast to "will choke", with the expected
health check result for each.

## Theme
**🌓 Auto / ☀️ Light / 🌙 Dark** in the nav. Auto follows the OS; the choice is remembered per browser.

## Roles and approvals
Add users in **Admin → Users** and put them in one group:

| Group | Can do |
|---|---|
| Viewers | Open dashboards and saved queries (read-only) and run them |
| Analysts | Write and run SQL in the editor, save queries, build dashboards, request approval, use AI review |
| Approvers | Everything Analysts can, plus approve / reject / revoke **other people's** heavy queries |

**Saving needs no approval. Only heavy queries need approval before they run.**
- Heavy = the health check rates it **Slow** or **Will choke** (`APPROVAL_LEVEL=slow`; set `choke`
  to require approval only for "Will choke"). If MySQL can't even plan it in 5 s, it counts as heavy.
- Light queries run for everyone straight away: in the editor, on dashboards, on read-only pages.
- A heavy query is blocked everywhere until approved: the owner saves it and clicks **Request
  approval**; an approver (not the owner, submitter or editor) approves it on **Approvals**.
  After that anyone can run it, including dashboard widgets (manual ↻ only, no auto-refresh).
- Approval is tied to the exact SQL + database (trailing `;` and spaces don't matter). Editing
  the SQL needs a new approval; approvers can revoke at any time. Every action is logged.
- Approvers may run a heavy query themselves from the editor with **Run anyway**; it's logged as
  an override (Admin → Query runs). Dashboards never run unapproved heavy queries.
- Everyone signed in can read saved SQL, including any values written in it.
- Everyone signs in at `/login/` (staff can still use `/admin/`).

## Dashboards
- **Dashboards** (home page) lists published dashboards and your drafts. Analysts create them
  with **+ New dashboard**, or from a saved query: **Add to dashboard → ＋ New dashboard…**.
- A new dashboard is a **draft** (only you see it). **✎ Edit** to add widgets, resize them
  (⅓ ½ ⅔ full), retitle, change the chart or X/Y per widget, reorder (drag ⠿ or ◀ ▶) and set
  auto-refresh. **Publish** to show it to everyone.
- Only the owner (or staff) edits, publishes or deletes a dashboard. Deleting it keeps the queries.

## Query health check
Before every editor run, the app asks MySQL for its plan (EXPLAIN; the query is not run) and shows
**Fast / Moderate / Slow / Will choke** with fixes: full table scans (with a suggested index),
joins without an index, `LIKE '%x'`, functions on columns in WHERE, big sorts, and more.
Heavy queries need approval (see above). Thresholds: `HEALTH_WARN_ROWS`,
`HEALTH_DANGER_ROWS`. Use **Check health** to see it without running.

## AI review (optional, Claude)
Set `ANTHROPIC_API_KEY` in `.env` to enable **Analyze with AI** (⌘/Ctrl+Shift+A). Approval
requests get an AI review automatically for the approver.
- Sent to Anthropic: SQL with comments removed and every string value replaced by a placeholder,
  the EXPLAIN plan (values redacted), table/column/index names and row counts. Never results.
- The suggested query must pass the same safety checks and is only placed in the editor, never run.
  Index ideas are copy-only advice; the app never changes the database.
- `AI_MODEL` (default `claude-opus-5-5`), `AI_EFFORT`, `AI_DAILY_LIMIT` per user, results cached
  per SQL for `AI_CACHE_HOURS`. Token usage is stored in Admin → Query analyses.
