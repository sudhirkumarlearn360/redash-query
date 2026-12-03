# Simple Dash

A small, self-hosted Redash-style tool for the team.
- **Queries:** write read-only SQL against your MySQL servers, save it, chart it.
- **Dashboards:** build them from saved queries, schedule refreshes, set alerts.
- **Sign-in:** Google only, with roles and approval for heavy queries.
- **Logs:** everything is in an audit log that is never deleted.

**Start here:**
- **Laptop:** [docs/LOCAL_TESTING.md](docs/LOCAL_TESTING.md): run, demo data, tests.
- **Production on AWS EC2:** [deploy/aws/README.md](deploy/aws/README.md) (nginx + gunicorn +
  systemd behind an ALB), or [deploy/docker/README.md](deploy/docker/README.md).
- **Google sign-in:** [docs/GOOGLE_SIGN_IN_SETUP.md](docs/GOOGLE_SIGN_IN_SETUP.md).
- **Check a setup:** `python manage.py doctor`.

## Features
- **Editor:**
  - CodeMirror with schema browser and autocomplete, Format SQL (Shift+Alt+F) and snippets (name + Tab).
  - Run the selection or the statement at the cursor; **Stop** (Esc) kills it on MySQL.
  - **Parameters** `{{ name }}` (text, number, date, date range with presets, dropdown) are bound
    safely, never pasted into the SQL.
- **Data sources:** several MySQL servers (Admin → Data sources). Passwords are encrypted. "Default"
  comes from `.env`.
- **Results:** every row, page by page (no silent truncation), sortable. Downloads as CSV, Excel,
  JSON, HTML or TSV.
- **Charts:** table, bar, stacked bar, horizontal bar, line, area, scatter, pie, number, counter
  (with change), and pivot table. Several Y columns and Group by are supported.
- **Dashboards:**
  - widgets in 4 sizes, plus Markdown text boxes;
  - **filters** built from query parameters (shareable link);
  - auto-refresh on the server;
  - embed a widget in an internal page;
  - favorites, tags, publish/draft, archive.
- **Saved queries:**
  - version history with diff and restore;
  - fork, tags, favorites, archive instead of delete;
  - **schedules** (every 15 / 30 min, hourly, daily, weekly) with stored results;
  - **alerts** by email (company addresses only) or Slack (webhooks are added by an Admin).
- **Safety:**
  - read-only sessions and time limits on MySQL; no file access, locks, `SLEEP` or other people's
    sessions; at most `RUN_CONCURRENCY` queries running at once per person;
  - a health check (EXPLAIN) on every run: **heavy queries need an approver** before anyone can run
    them. An approval covers the parameter values the approver saw, or lighter ones;
  - an optional Claude AI review;
  - Google-only sign-in, roles (Owner, Admin, Approver, Analyst, Viewer);
  - a permanent audit log.
- **Search everywhere:** Ctrl/⌘ + K.

## Config (`.env`)
Every setting lives in `.env`, which is never committed. `.env.example` lists them all with
explanations. Real environment variables override `.env`. `ENVIRONMENT=production` refuses unsafe
settings at startup (SQLite, DEBUG, missing secrets, http `SITE_URL`).

## Sign-in (Google only)
Everyone signs in with their company Google Workspace account: the app, the admin panel, everything.
Nobody has a password, and none is stored.

**Set up Google (once):** full step-by-step guide with troubleshooting:
[docs/GOOGLE_SIGN_IN_SETUP.md](docs/GOOGLE_SIGN_IN_SETUP.md). Short version:
1. Google Cloud console > APIs & Services > **OAuth consent screen**:
   - **Internal** if all company domains belong to *one* Google Workspace organisation.
   - **External**, then *Publish app*, if they are separate organisations: Internal lets in only one org.
     The domain list and "an admin adds people first" below still keep everyone else out.
   - Scopes: `openid`, `email`, `profile` (no Google review needed).
2. **Credentials > Create OAuth client ID > Web application.** Authorised redirect URIs:
   `http://127.0.0.1:8000/login/google/callback/` (local) and `https://<your host>/login/google/callback/`.
3. In `.env`: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
   `SSO_ALLOWED_DOMAINS=careers360.com,careers360.in,entrance360.com,entrance360.in,academia360.in`,
   and `SITE_URL` (the address people open; `https://…` when `DEBUG=0`, and its host in `ALLOWED_HOSTS`).
   Behind nginx / a load balancer that terminates TLS, also `BEHIND_TLS_PROXY=1`.

**Who can sign in:** only people an admin has added, with a company address. Google must also report the
account's Workspace organisation (`hd`) as one of the listed domains, so personal Gmail accounts can't get
in. At the first sign-in the person's Google account ID is linked; if their address is later given to
someone else, that new account is refused until an admin checks it.

**Adding people:** Admin > Users > *Add*: their Google email and a role (Viewer, Analyst, Approver; the Owner
can also add Admins). See [Roles and approvals](#roles-and-approvals).
Or on the server: `manage.py sso_add_user a@careers360.com b@careers360.in --role Analyst`.
Give an old account an email (keeps its queries and history):
`manage.py sso_set_owner you@careers360.com --existing admin` (makes you the Owner).

**Removing access:** Admin > Users > untick **Active** (or the *Turn off access* action). They're signed out
on their next click. *Sign out everywhere now* ends all their sessions but keeps access. Users can't be
deleted: their queries and audit history would lose their owner.

**Sessions:** last `SESSION_HOURS` (12). After that, one click on *Sign in with Google* again. **Log out**
signs out of Simple Dash only; you stay signed in to Google. If a session ends mid-work, the page shows
*Sign in again* (opens a new tab, so unsaved SQL stays), then retry.

**Emergency access** (Google down, or not set up yet), on the server:
`manage.py sso_login_link you@careers360.com` prints a link that works once, for `LOGIN_LINK_MINUTES` (10).
Opening it shows a *Sign in* button, so link previews in chat or mail can't use it up.

**Audit:** Admin > *Login events* lists every sign-in, refusal (with the reason), sign-out and issued link.

Upgrading an existing install: `migrate` removes every stored password and ends current sessions. Run
`sso_add_user … --existing <username>` for each existing account (or let an admin set emails), then sign in
with Google. (Going back to a password build would need `manage.py changepassword`.)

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
  renamed tables and columns and reloads automatically; the refresh button next to the database dropdown forces it now.
- The sidebar lists up to 200 tables at a time (filter to find more).
- Dashboard results are cached for `RESULT_CACHE_SECONDS` (scheduled ones: stored until the next run); the refresh
  button on a card re-runs it.

## Safety
- Only one statement per run: SELECT, WITH, SHOW, DESCRIBE or EXPLAIN.
- Each run is a read-only transaction with a server-side timeout and a size cap.
- `EXPLAIN ANALYZE` is refused: it runs the whole query (use **Check health** for an estimate).
- Outside local testing, use a MySQL user that only has SELECT.

## Tests
`.venv/bin/python manage.py test dash`, the same on MySQL, and the browser suites in `e2e/`: see
[docs/LOCAL_TESTING.md](docs/LOCAL_TESTING.md#4-automated-tests).

`test-queries.sql` has sample queries for `counselqueue`, from fast to "will choke", with the expected
health check result for each.

## Theme
**Auto / Light / Dark** in the nav. Auto follows the OS; the choice is remembered per browser.

## Roles and approvals
Everyone has exactly **one role**, set in **Admin → Users → Role**:

| Role | Can do | Who can give it |
|---|---|---|
| **Owner** (only one) | Everything, including adding and removing **Admins** and handing over ownership | Transfer only (below) |
| **Admin** (any number) | Everything in the app: run, approve heavy queries, download, edit any query or dashboard, see every log. Adds and manages Approvers, Analysts and Viewers | Owner |
| Approver | Everything Analysts can, plus approve / reject / revoke **other people's** heavy queries | Owner, Admins |
| Analyst | Write and run SQL in the editor, save queries, build dashboards, request approval, use AI review, download | Owner, Admins |
| Viewer | Open dashboards and saved queries (read-only) and run them | Owner, Admins |

- Nobody changes their own role or turns off their own access. Admins can't touch the Owner or other
  Admins (their pages are view-only for Admins). The database itself allows only one Owner.
- **Hand over ownership:** the Owner opens Admin → Users, ticks one **Admin**, and picks
  *Transfer ownership to this Admin…* → confirm. The old Owner becomes an Admin.
- **Owner left or locked out:** on the server, `manage.py sso_set_owner new.owner@careers360.com`.
- The Groups page is read-only: the roles are defined in code (`dash/roles.py`), so nobody can quietly change
  what a role may do.

**Logs are kept forever.** Nothing can edit or delete them, not even the Owner (no delete in the admin, and
the models refuse it). Admin → **Audit log** shows who did what and when (from the app, the admin panel or
a server command): people added, role changes, access on/off, sign-out-everywhere, Google account
linked/unlinked, ownership transfers, queries created / edited (old and new SQL) / deleted (full copy),
approvals, and dashboards and widgets added / changed / published / deleted. Other logs: **Login events**
(sign-ins and refusals), **Query runs**, **Download logs**, **Query reviews** (approval history; kept even
when the query is deleted), **Query analysis** (AI reviews), **Login links**. People are never deleted
(turn their access off instead), so history always shows who it was. Each entry is a few hundred bytes.

**Saving needs no approval. Only heavy queries need approval before they run.**
- Heavy = the health check rates it **Slow** or **Will choke** (`APPROVAL_LEVEL=slow`; set `choke`
  to require approval only for "Will choke"). If MySQL can't even plan it in 5 s, it counts as heavy.
- Light queries run for everyone straight away: in the editor, on dashboards, on read-only pages.
- A heavy query is blocked everywhere until approved: the owner saves it and clicks **Request
  approval**; an approver (not the owner, submitter or editor) approves it on **Approvals**.
  After that anyone can run it, including dashboard widgets (refreshed by hand or by the scheduler).
- Approval is tied to the exact SQL + database (trailing `;` and spaces don't matter). Editing
  the SQL needs a new approval; approvers can revoke at any time. Every action is logged.
- Approvers may run a heavy query themselves from the editor with **Run anyway**; it's logged as
  an override (Admin → Query runs). Dashboards never run unapproved heavy queries.
- Everyone signed in can read saved SQL, including any values written in it.
- Everyone signs in at `/login/` (staff can still use `/admin/`).

## Dashboards
- **Dashboards** (home page) lists published dashboards and your drafts. Analysts create them
  with **+ New dashboard**, or from a saved query: **Add to dashboard → + New dashboard…**.
- A new dashboard is a **draft** (only you see it). **Edit** to:
  - add query widgets and Markdown text boxes;
  - resize them (⅓ ½ ⅔ full) and retitle them;
  - change the chart, X/Y and Group by per widget;
  - reorder them (drag the grip or use the arrows);
  - pick **filters** (any `{{ parameter }}` the widgets' queries use) and set auto-refresh. With
    auto-refresh on, the scheduler refreshes the widgets on the server.

  **Publish** to show it to everyone.
- **Embed** (the code icon on a widget) copies an `<iframe>` for an internal page.
  - The host site must be listed in `EMBED_ALLOWED_ORIGINS`.
  - Viewers must be signed in.
- Only the owner (or staff) edits, publishes or archives a dashboard. Archiving keeps everything;
  restore it from **Archived**.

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
