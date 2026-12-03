# Run and test Simple Dash on your laptop

The same code runs locally and in production. `.env` decides which:

| | Local (default) | Local, production-like | EC2 production |
|---|---|---|---|
| `ENVIRONMENT` | `development` | `development` | `production` |
| App database | SQLite file `app.sqlite3` | MySQL (Docker) | MySQL on the EC2 |
| Cache | folder `.cache/` | Redis (Docker) | Redis |
| Web server | `manage.py runserver` | gunicorn in Docker | nginx + gunicorn behind the ALB |
| Scheduler | `manage.py run_scheduler` (2nd terminal) | `scheduler` container | `simpledash-scheduler` service |

Nothing extra is needed for the first column. Production rules (no SQLite, Redis, https, secrets)
apply only when `ENVIRONMENT=production`. See [deploy/aws/README.md](../deploy/aws/README.md).

## 1. First time
```bash
cd simple-dash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env
```

**Fill in `.env`:**
| Key | Value |
|---|---|
| `SECRET_KEY` | any random text locally |
| `MYSQL_HOST`, `MYSQL_USER`, `MYSQL_PASSWORD` | the MySQL you want to query (e.g. your local MySQL) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `SSO_ALLOWED_DOMAINS` | Google sign-in, from [GOOGLE_SIGN_IN_SETUP.md](GOOGLE_SIGN_IN_SETUP.md). Optional locally (see step 2). |

Then create the database and make yourself the Owner:
```bash
.venv/bin/python manage.py migrate
.venv/bin/python manage.py sso_set_owner you@careers360.com
```

## 2. Run it
```bash
.venv/bin/python manage.py runserver 127.0.0.1:8000        # terminal 1
.venv/bin/python manage.py run_scheduler                    # terminal 2 (schedules + alerts; optional)
```

Open **http://127.0.0.1:8000**, not `localhost`: Google's redirect address and the session cookie use
`127.0.0.1`.

**Without Google set up,** sign in with a one-time link:
```bash
.venv/bin/python manage.py sso_login_link you@careers360.com
```

**Check everything at once:**
```bash
.venv/bin/python manage.py doctor
```

`doctor` checks the database, migrations, cache, sign-in, Owner, data sources, email and scheduler.
Locally, warnings about root, email or the scheduler are expected.

## 3. Demo data (to click through every feature)
```bash
.venv/bin/python manage.py seed_demo            # --reset to rebuild
```

**It creates:**
- a MySQL database `simpledash_demo` with an `orders` table (20,000 rows; needs CREATE rights,
  local root is fine);
- the published dashboard **Demo: Sales**, with:
  - a Period filter and a text box;
  - an area chart, a stacked bar, a pivot table, a counter, and a bar chart with a City dropdown;
  - auto-refresh every 15 minutes;
- an hourly schedule on one query, an alert on it, and the snippet `last_30_days`.

Start `run_scheduler` to watch the schedule and alert work. Alert emails are printed in its terminal
while `EMAIL_HOST` is empty.

**Things to try:**
- **Editor:** pick a data source and database, write `WHERE city = {{ city }}`, set the parameter's
  type, then Format, Run, Stop.
- **Query toolbar:** star, fork, version history and restore, archive and restore, tags.
- **Search:** Ctrl/⌘ + K finds queries, dashboards, snippets and tables.
- **Snippets:** type `last_30_days` in the editor, then Tab.
- **Dashboards:** Edit, add a text box, tick a filter, change chart types and Group by, Embed.
- **Admin:** roles, data sources (Test connection), Audit log, Login events, Alerts.

## 4. Automated tests
```bash
.venv/bin/python manage.py test dash                          # Django tests on SQLite (~30 s)
APP_DB_HOST=127.0.0.1 APP_DB_NAME=simpledash_local APP_DB_USER=root APP_DB_PASSWORD= \
  .venv/bin/python manage.py test dash --noinput               # the same tests on MySQL (production path)
node dash/jstests/complete.test.js && node dash/jstests/sqltools.test.js   # editor JavaScript
```

**Browser tests** (Google Chrome + the local MySQL with the `counselqueue` database):
```bash
cd e2e && npm install && node run.js           # all suites (~5 min)
ONLY=30_ node run.js                           # one suite
HEADED=1 node run.js                           # watch it in a real browser
```

**They never touch your data.** Each run uses a brand-new database file and cache in
`e2e/artifacts/run-<time>/`, on port 8002. Your server on 8000 and its audit log are left alone.
Failure screenshots land in that folder too, and you can delete old run folders whenever you like.

**Production-like on your laptop (Docker):** see
[deploy/docker/README.md](../deploy/docker/README.md). This runs MySQL, Redis, gunicorn and the
scheduler at http://localhost:8080.

## 5. Common local problems
| Problem | Fix |
|---|---|
| "Sign-in took too long or was started in another tab" | Use http://127.0.0.1:8000, not localhost. |
| Google: `redirect_uri_mismatch` | Add `http://127.0.0.1:8000/login/google/callback/` to the Google client, then wait a few minutes. |
| Schedules never run | Start `manage.py run_scheduler`. `doctor` shows whether it is running. |
| A heavy query won't run | Request approval; an Approver, Admin or the Owner approves it. Approvers can also click *Run anyway* (logged). |
| `ImproperlyConfigured: Settings (…)` | The message names the missing or wrong `.env` value. |
