#!/usr/bin/env bash
# Restore the app database from a backup file (stops the app while restoring).
#   sudo /opt/simpledash/app/deploy/aws/restore.sh /var/lib/simpledash/backups/simpledash-YYYYmmdd-HHMMSS.sql.gz
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run with sudo"; exit 1; }
FILE="${1:?usage: restore.sh <backup .sql.gz>}"
read -r -p "This replaces ALL current Simple Dash data with $FILE. Type RESTORE to continue: " ok
[ "$ok" = RESTORE ] || { echo "cancelled"; exit 1; }
systemctl stop simpledash simpledash-scheduler
gunzip -c "$FILE" | mysql --defaults-extra-file=/etc/simpledash/backup.cnf simpledash
systemctl start simpledash simpledash-scheduler
echo "restored from $FILE (everyone signs in again: backups hold no sessions)"
