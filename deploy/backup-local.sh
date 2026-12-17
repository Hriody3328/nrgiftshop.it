#!/usr/bin/env bash
# Local database dump of NR Gift Shop on the server (pg_dump -Fc); keeps the newest $KEEP dumps.
# Media (product photos) are NOT included: see docs/ops/deploy.md "Backups".
#
#   deploy/backup-local.sh [tag]          # tag: nightly | pre-deploy | manual (default)
#   cron (deploy user): 15 3 * * * /srv/apps/nrgift/deploy/backup-local.sh nightly >/dev/null
set -euo pipefail

APP_DIR=${APP_DIR:-/srv/apps/nrgift}
BACKUP_DIR=${BACKUP_DIR:-/srv/backups/nrgift}
KEEP=${KEEP:-14}
tag=${1:-manual}

cd "$APP_DIR"
mkdir -p "$BACKUP_DIR"
umask 077
out="$BACKUP_DIR/nrgift-$(date +%Y%m%d-%H%M%S)-$tag.dump"
docker compose -f docker/compose.prod.yml -f docker/compose.edge.yml exec -T db \
	sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >"$out.part"
mv "$out.part" "$out"

# Keep the newest $KEEP dumps.
ls -1t "$BACKUP_DIR"/nrgift-*.dump | tail -n +"$((KEEP + 1))" | xargs -r rm --
echo "$out"
