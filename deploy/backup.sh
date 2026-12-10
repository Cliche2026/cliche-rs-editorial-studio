#!/bin/sh
# Nightly: compressed dumps of both databases + media archive, kept BACKUP_KEEP_DAYS days.
# Copy /backups off the server (e.g. rclone to Cliché-owned storage); a backup on the same disk is not a backup.
set -eu
d=$(date +%Y-%m-%d)
for db in studio n8n; do
  pg_dump -h db -U studio -Fc "$db" > "/backups/$db-$d.dump"
done
tar -czf "/backups/storage-$d.tgz" -C /data storage
find /backups -type f -mtime +"${BACKUP_KEEP_DAYS:-14}" -delete
echo "backup $d ok"
