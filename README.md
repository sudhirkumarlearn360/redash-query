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
- `MAX_ROWS` (1000), `QUERY_TIMEOUT_MS` (30000), `SCHEMA_CACHE_SECONDS` (600), `RESULT_CACHE_SECONDS` (300)

Real environment variables override `.env`. Without `MYSQL_DB`, pick a database in the sidebar or write tables as `db.table`.

## Large databases
- Queries without a `LIMIT` get one added automatically, so MySQL stops after `MAX_ROWS`.
- Schemas are cached; use **reload schema** in the sidebar after DDL changes.
- The sidebar lists up to 200 tables at a time (filter to find more).
- Dashboard results are cached for `RESULT_CACHE_SECONDS`; use **↻** on a card to refresh it.

## Safety
- Only one statement per run: SELECT, WITH, SHOW, DESCRIBE or EXPLAIN.
- Each run is a read-only transaction with a server-side timeout and a row limit.
- Outside local testing, use a MySQL user that only has SELECT.

## Tests
`.venv/bin/python manage.py test`
