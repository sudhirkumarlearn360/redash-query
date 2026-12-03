#!/usr/bin/env bash
# Nightly backup of the app database (people, queries, dashboards, logs). Keeps 14 days.
# Optional: S3_BACKUP_URI=s3://bucket/simpledash/ in /etc/simpledash/backup.env to copy each file to S3.
set -euo pipefail
DIR=/var/lib/simpledash/backups
KEEP_DAYS="${KEEP_DAYS:-14}"
[ -f /etc/simpledash/backup.env ] && . /etc/simpledash/backup.env
mkdir -p "$DIR"
FILE="$DIR/simpledash-$(date +%Y%m%d-%H%M%S).sql.gz"
mysqldump --defaults-extra-file=/etc/simpledash/backup.cnf --single-transaction --quick --routines \
  --no-tablespaces simpledash | gzip -9 > "$FILE.part"
mv "$FILE.part" "$FILE"
echo "backup: $FILE ($(du -h "$FILE" | cut -f1))"
if [ -n "${S3_BACKUP_URI:-}" ] && command -v aws >/dev/null; then
  aws s3 cp --only-show-errors "$FILE" "$S3_BACKUP_URI" && echo "copied to $S3_BACKUP_URI"
fi
find "$DIR" -name 'simpledash-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
