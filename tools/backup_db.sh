#!/bin/sh
# Daily PostgreSQL backup (metadata, users, audit log). Recordings are on the NAS; proxies/exports are re-creatable.
# Cron example:  15 2 * * *  /opt/aircast/tools/backup_db.sh /backups/aircast
set -eu
DEST="${1:-./backups}"; mkdir -p "$DEST"
STAMP="$(date +%Y%m%d_%H%M%S)"
docker compose -f "$(dirname "$0")/../docker-compose.yml" exec -T db pg_dump -U aircast -Fc aircast > "$DEST/aircast_$STAMP.dump"
find "$DEST" -name 'aircast_*.dump' -mtime +14 -delete
echo "backup written: $DEST/aircast_$STAMP.dump"
