#!/usr/bin/env bash
# Nightly backup of the app database (people, queries, dashboards, logs). Keeps 14 days.
# Optional: S3_BACKUP_URI=s3://bucket/simpledash/ in /etc/simpledash/backup.env to copy each file to S3
# (encrypted with KMS there). Sign-in sessions are left out: a backup must not let anyone take over a session.
set -euo pipefail
umask 077                                  # dumps readable by the app user only
DIR=/var/lib/simpledash/backups
KEEP_DAYS="${KEEP_DAYS:-14}"
CNF=/etc/simpledash/backup.cnf
[ -f /etc/simpledash/backup.env ] && . /etc/simpledash/backup.env
mkdir -p "$DIR"
FILE="$DIR/simpledash-$(date +%Y%m%d-%H%M%S).sql.gz"
{
  mysqldump --defaults-extra-file="$CNF" --single-transaction --quick --routines --no-tablespaces \
    --ignore-table=simpledash.django_session simpledash
  mysqldump --defaults-extra-file="$CNF" --no-data --no-tablespaces simpledash django_session
} | gzip -9 > "$FILE.part"
mv "$FILE.part" "$FILE"
echo "backup: $FILE ($(du -h "$FILE" | cut -f1))"
if [ -n "${S3_BACKUP_URI:-}" ] && command -v aws >/dev/null; then
  aws s3 cp --only-show-errors --sse aws:kms "$FILE" "$S3_BACKUP_URI" && echo "copied to $S3_BACKUP_URI"
fi
find "$DIR" -name 'simpledash-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
