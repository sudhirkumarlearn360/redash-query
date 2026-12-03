#!/bin/sh
# web: migrate (once, with a lock in the DB), collect static files, start gunicorn.
# scheduler: run the background scheduler.  Anything else: run it (e.g. `manage.py doctor`).
set -e
case "$1" in
  web)
    python manage.py migrate --noinput
    python manage.py collectstatic --noinput --verbosity 0
    exec gunicorn -c deploy/gunicorn.conf.py wsgi:application ;;
  scheduler)
    exec python manage.py run_scheduler ;;
  *)
    exec "$@" ;;
esac
