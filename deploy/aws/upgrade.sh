#!/usr/bin/env bash
# Deploy the latest code (also the first start after bootstrap). Run as root:
#   sudo /opt/simpledash/app/deploy/aws/upgrade.sh [branch]
# Code and packages stay owned by root (the app can't change them); Django commands run as the app user.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run with sudo: sudo $0 $*"; exit 1; }
BASE=/opt/simpledash
# Root runs git, pip and the venv below, so nothing in $BASE may be changeable by anyone but root
# (an install from an older bootstrap had the app user own it: run bootstrap.sh again to fix that).
# Checked with find only (no git command runs before this passes). -L: a symlink counts as what it
# points to, so a link into a folder the app user can write fails the check too.
bad=$(find -L "$BASE" \( ! -user root -o -perm /022 \) -print -quit 2>&1)
if [ -n "$bad" ]; then
  echo "Refusing to run: $bad is not owned by root (or is writable by others)."
  echo "Fix ownership by running deploy/aws/bootstrap.sh again (same command as the first install)."
  exit 1
fi
SRC=$(cat "$BASE/.src" 2>/dev/null || echo "$BASE/app")
APP_USER=simpledash
BRANCH="${1:-}"
cd "$SRC"
as_app() { runuser -u "$APP_USER" -- "$BASE/venv/bin/python" manage.py "$@"; }

echo "==> Code"
git fetch --quiet origin
if [ -n "$BRANCH" ]; then git checkout --quiet "$BRANCH"; fi
git pull --ff-only --quiet
chmod -R go-w "$(git rev-parse --show-toplevel)"
echo "    now at $(git log --oneline -1)"

echo "==> Backup before migrating"
systemctl start simpledash-backup.service || echo "    (backup failed - continuing; see: journalctl -u simpledash-backup)"

echo "==> Python packages"
"$BASE/venv/bin/pip" install --quiet -r requirements.txt

echo "==> Database migrations and static files"
as_app migrate --noinput
as_app collectstatic --noinput --verbosity 0
as_app check --deploy --fail-level ERROR

echo "==> Restart"
systemctl restart simpledash simpledash-scheduler
for i in $(seq 1 20); do
  if curl -fs --unix-socket /run/simpledash/gunicorn.sock http://localhost/healthz >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fs --unix-socket /run/simpledash/gunicorn.sock http://localhost/healthz && echo

echo "==> Doctor"
as_app doctor || true
echo "Deployed. From your laptop: deploy/smoke_test.sh https://<your domain>"
