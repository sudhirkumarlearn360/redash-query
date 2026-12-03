#!/usr/bin/env bash
# Deploy the latest code (also the first start after bootstrap). Run as the app user:
#   sudo -u simpledash /opt/simpledash/app/deploy/aws/upgrade.sh [branch]
set -euo pipefail
BASE=/opt/simpledash
SRC=$(cat "$BASE/.src" 2>/dev/null || echo "$BASE/app")
BRANCH="${1:-}"
cd "$SRC"

echo "==> Code"
git fetch --quiet origin
if [ -n "$BRANCH" ]; then git checkout --quiet "$BRANCH"; fi
git pull --ff-only --quiet
echo "    now at $(git log --oneline -1)"

echo "==> Backup before migrating"
"$SRC/deploy/aws/backup.sh" || echo "    (backup failed - continuing; check /etc/simpledash/backup.cnf)"

echo "==> Python packages"
"$BASE/venv/bin/pip" install --quiet -r requirements.txt

echo "==> Database migrations and static files"
"$BASE/venv/bin/python" manage.py migrate --noinput
"$BASE/venv/bin/python" manage.py collectstatic --noinput --verbosity 0
"$BASE/venv/bin/python" manage.py check --deploy --fail-level ERROR

echo "==> Restart"
sudo systemctl restart simpledash simpledash-scheduler
for i in $(seq 1 20); do
  if curl -fs --unix-socket /run/simpledash/gunicorn.sock http://localhost/healthz >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fs --unix-socket /run/simpledash/gunicorn.sock http://localhost/healthz && echo

echo "==> Doctor"
"$BASE/venv/bin/python" manage.py doctor || true
echo "Deployed. From your laptop: deploy/smoke_test.sh https://<your domain>"
