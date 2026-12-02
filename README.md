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
- `MAX_ROWS` (1000), `QUERY_TIMEOUT_MS` (30000), `SCHEMA_CACHE_SECONDS` (600), `SCHEMA_CHECK_SECONDS` (30), `RESULT_CACHE_SECONDS` (300)

Real environment variables override `.env`. Without `MYSQL_DB`, pick a database in the sidebar or write tables as `db.table`.

## Large databases
- Queries without a `LIMIT` get one added automatically, so MySQL stops after `MAX_ROWS`.
- Schemas are cached. A cheap check (every `SCHEMA_CHECK_SECONDS`, default 30) spots new, dropped or
  renamed tables and columns and reloads automatically; **↻** next to the database dropdown forces it now.
- The sidebar lists up to 200 tables at a time (filter to find more).
- Dashboard results are cached for `RESULT_CACHE_SECONDS`; use **↻** on a card to refresh it.

## Safety
- Only one statement per run: SELECT, WITH, SHOW, DESCRIBE or EXPLAIN.
- Each run is a read-only transaction with a server-side timeout and a row limit.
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
| Viewers | See the dashboard and run approved queries (read-only) |
| Analysts | Write and run SQL in the editor, save queries, request approval, use AI review |
| Approvers | Everything Analysts can, plus approve / reject / revoke **other people's** queries |

- Saved queries start as **Draft**. The owner clicks **Request approval**; an approver reviews it on
  **Approvals**. Only approved queries reach the dashboard and Viewers.
- Approval is tied to the exact SQL: editing it sends the query back to Draft.
- Nobody can approve a query they own, submitted, or edited. Every action is logged.
- Everyone signs in at `/login/` (staff can still use `/admin/`).

## Query health check
Before every editor run, the app asks MySQL for its plan (EXPLAIN; the query is not run) and shows
**Fast / Moderate / Slow / Will choke** with fixes: full table scans (with a suggested index),
joins without an index, `LIKE '%x'`, functions on columns in WHERE, big sorts, and more.
"Will choke" queries need a second click (**Run anyway**). Thresholds: `HEALTH_WARN_ROWS`,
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
