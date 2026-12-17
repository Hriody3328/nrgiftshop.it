#!/usr/bin/env bash
# Update NR Gift Shop on the server to the latest commit on main (docs/ops/deploy.md):
# database dump first, then pull, rebuild and restart. `web` runs `migrate` on start.
#
#   ssh deploy@<server> /srv/apps/nrgift/deploy/update.sh
set -euo pipefail

APP_DIR=${APP_DIR:-/srv/apps/nrgift}
cd "$APP_DIR"
compose=(docker compose -f docker/compose.prod.yml -f docker/compose.edge.yml)

if [ -n "$("${compose[@]}" ps --status running --quiet db)" ]; then
	echo "== database dump before the update"
	"$APP_DIR/deploy/backup-local.sh" pre-deploy
fi

echo "== pull"
before=$(git rev-parse --short HEAD)
git pull --ff-only
after=$(git rev-parse --short HEAD)
echo "$before -> $after"

echo "== build and restart"
"${compose[@]}" up -d --build --remove-orphans
# The Caddy files are single-file bind mounts: `git pull` writes new files (new inodes) that a
# running container never sees, and `up` does not recreate it for a content change. Restart it.
"${compose[@]}" restart caddy

echo "== clean old images"
docker image prune -f >/dev/null

"${compose[@]}" ps
echo "Done: $after."
echo "Roll back: git checkout $before && ${compose[*]} up -d --build"
echo "           (restore the pre-deploy dump too if a migration ran; then git checkout main)"
