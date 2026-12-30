#!/usr/bin/env bash
# Restore the latest backup: database into an EMPTY database, media into a target directory.
#
# Required env: DATABASE_URL (the empty target DB), RESTIC_PASSWORD, RESTIC_REPOSITORY
# Optional env: RCLONE_CONFIG, RESTIC_HOST (default nrgift), MEDIA_RESTORE_DIR (default /restore)
# pg_restore --clean --if-exists lets the dump re-create the extensions that a template1-based DB already has.
# Refuses to touch a database that already has tables. Media lands in
# $MEDIA_RESTORE_DIR/<original path> (e.g. /restore/data/media/public); move it into the volume yourself.
set -euo pipefail

export RESTIC_HOST="${RESTIC_HOST:-nrgift}"
MEDIA_RESTORE_DIR="${MEDIA_RESTORE_DIR:-/restore}"

fail() {
    echo "RESTORE FAILED: $*" >&2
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
tables="$(psql -Atc "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")"
[ "$tables" = "0" ] || fail "target database is not empty ($tables tables in schema public)"

echo "[restore] snapshots in the repository:"
restic snapshots --compact --host "$RESTIC_HOST"

echo "[restore] database (latest snapshot tagged db)"
# PostgreSQL 17's pg_restore needs -d (it no longer falls back to PGDATABASE); the password stays
# in PGPASSWORD, so only the database name is on the command line.
restic dump --host "$RESTIC_HOST" --tag db latest /db.dump \
    | pg_restore --exit-on-error --clean --if-exists --no-owner --dbname="$PGDATABASE"

echo "[restore] media (latest snapshot tagged media) -> $MEDIA_RESTORE_DIR"
mkdir -p "$MEDIA_RESTORE_DIR"
restic restore latest --host "$RESTIC_HOST" --tag media --target "$MEDIA_RESTORE_DIR"

echo "[restore] OK"
