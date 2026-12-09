#!/usr/bin/env bash
# Nightly backup: PostgreSQL dump (custom format) + media -> restic repo (encrypted before upload).
# Production repo: RESTIC_REPOSITORY=rclone:gdrive:<folder>  (rclone remote "gdrive:" = Google Drive,
# owner decision P2). CI uses a plain directory as the repo.
#
# Required env: DATABASE_URL, RESTIC_PASSWORD, RESTIC_REPOSITORY
# Optional env: RCLONE_CONFIG (rclone.conf path), MEDIA_DIR (default /data/media),
#               RESTIC_HOST (default nrgift), KEEP_WITHIN (default 30d)
# Exit code: 0 = backup and retention OK, non-zero = FAILED (a message is printed to stderr).
set -euo pipefail

MEDIA_DIR="${MEDIA_DIR:-/data/media}"
export RESTIC_HOST="${RESTIC_HOST:-nrgift}"
KEEP_WITHIN="${KEEP_WITHIN:-30d}"

fail() {
    echo "BACKUP FAILED: $*" >&2
    exit 1
}
# Connection settings for psql / pg_dump / pg_restore come from DATABASE_URL, parsed here and
# passed through PG* environment variables, so the password never shows up in `ps` output.
db_env() {
    eval "$(python3 - <<'PY'
import os, shlex
from urllib.parse import unquote, urlparse

u = urlparse(os.environ["DATABASE_URL"])
pairs = {
    "PGHOST": u.hostname or "", "PGPORT": str(u.port or 5432), "PGUSER": unquote(u.username or ""),
    "PGPASSWORD": unquote(u.password or ""), "PGDATABASE": u.path.lstrip("/"),
}
for key, value in pairs.items():
    print(f"export {key}={shlex.quote(value)}")
PY
)"
}

trap 'fail "step failed at line $LINENO (see output above)"' ERR

for var in DATABASE_URL RESTIC_PASSWORD RESTIC_REPOSITORY; do
    [ -n "${!var:-}" ] || fail "environment variable $var is not set"
done
db_env
[ -d "$MEDIA_DIR" ] || fail "media directory $MEDIA_DIR does not exist"

echo "[backup] repository: ${RESTIC_REPOSITORY}"

# First run: create the repository (restic cat config fails when none exists).
if ! restic cat config >/dev/null 2>&1; then
    echo "[backup] repository not found, initialising it"
    restic init
fi

echo "[backup] database dump"
# --stdin-from-command: restic aborts (no snapshot) when pg_dump exits non-zero.
restic backup --host "$RESTIC_HOST" --tag db --stdin-filename db.dump --stdin-from-command -- \
    pg_dump --format=custom --no-owner

echo "[backup] media files (public + private)"
restic backup --host "$RESTIC_HOST" --tag media "$MEDIA_DIR"

echo "[backup] retention: keep ${KEEP_WITHIN}, prune the rest"
restic forget --host "$RESTIC_HOST" --keep-within "$KEEP_WITHIN" --group-by host,tags --prune

echo "[backup] verifying repository metadata"
restic check

echo "[backup] OK"
