#!/usr/bin/env bash
# The test site on the server (docs/ops/demo.md). It only reads from the real shop, and only in
# `setup`; everything it writes is in the demo's own folder, database and volumes. It deletes no
# files: a reset replaces the demo's database and puts the first pictures back.
#
#   ssh deploy@<server> /srv/apps/nrgift-demo/deploy/demo.sh setup    # once: secrets, seed, start
#   ssh deploy@<server> /srv/apps/nrgift-demo/deploy/demo.sh update   # latest main
#   ssh deploy@<server> /srv/apps/nrgift-demo/deploy/demo.sh reset    # test data back to the seed
set -euo pipefail

DEMO_DIR=/srv/apps/nrgift-demo
LIVE_DIR=/srv/apps/nrgift
SEED_DIR=/srv/backups/nrgift-demo-seed
STATE=.demo-state # new | loading | ready
cd "$DEMO_DIR"
demo=(docker compose -p nr-gift-shop-demo -f docker/compose.prod.yml -f docker/compose.demo.yml)
live=(docker compose -p nr-gift-shop --project-directory "$LIVE_DIR/docker" -f "$LIVE_DIR/docker/compose.prod.yml" -f "$LIVE_DIR/docker/compose.edge.yml")

state() { cat "$STATE" 2>/dev/null || echo new; }

write_secrets() {
	python3 - <<'PY'
import os, secrets
def write(name, lines):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
password = secrets.token_hex(24)
# A command typed here without compose.demo.yml must not mean the real shop's project.
write("docker/.env", ["COMPOSE_PROJECT_NAME=nr-gift-shop-demo", "EDGE_ALIAS=nrgift-demo-app"])
write(".env.db", ["POSTGRES_USER=nrgift_demo", f"POSTGRES_PASSWORD={password}", "POSTGRES_DB=nrgift_demo"])
write(".env", [
    f"SECRET_KEY={secrets.token_urlsafe(60)}",
    f"DATABASE_URL=postgres://nrgift_demo:{password}@db:5432/nrgift_demo",
    "ALLOWED_HOSTS=demo.nrgiftshop.it,demo-portal.nrgiftshop.it",
    "SITE_URL=https://demo.nrgiftshop.it",
    "PORTAL_URL=https://demo-portal.nrgiftshop.it",
    f"IP_HASH_SALT={secrets.token_hex(32)}",
    f"PICKUP_PIN_KEY={secrets.token_hex(32)}",
    "OWNER_ALERT_EMAIL=demo@example.invalid",
    "ALLAUTH_TRUSTED_PROXY_COUNT=1",
    "CUSTOMER_ACCOUNTS_ENABLED=True",
])
PY
}

# One copy of the real shop, made once. A reset goes back to this copy, so the data of customers
# who order later never reaches the demo. Private files (labels, return photos) are not copied.
make_seed() {
	umask 077
	mkdir -p "$SEED_DIR"
	"${live[@]}" exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' </dev/null >"$SEED_DIR/seed.dump.part"
	"${live[@]}" exec -T web tar -C /data/media -czf - public </dev/null >"$SEED_DIR/media.tgz.part"
	mv "$SEED_DIR/media.tgz.part" "$SEED_DIR/media.tgz"
	mv "$SEED_DIR/seed.dump.part" "$SEED_DIR/seed.dump"
}

load_seed() {
	if [ ! -s "$SEED_DIR/seed.dump" ] || [ ! -s "$SEED_DIR/media.tgz" ]; then
		echo "No seed in $SEED_DIR." >&2
		exit 1
	fi
	echo loading >"$STATE" # until the end: a half-loaded database is never started
	"${demo[@]}" stop web tick watchdog caddy </dev/null
	"${demo[@]}" up -d --wait db </dev/null
	# Connects as the demo's own user to the demo's own container: the name is checked anyway.
	"${demo[@]}" exec -T db sh -c 'test "$POSTGRES_DB" = nrgift_demo && dropdb --force --if-exists -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"' </dev/null
	"${demo[@]}" exec -T db sh -c 'pg_restore --no-owner --no-acl --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <"$SEED_DIR/seed.dump"
	# No second factor of the real portal is kept here, nobody stays logged in, nothing waits to be
	# sent, no Telegram account is linked. Order numbers start at a new place each time: PayPal
	# refuses an invoice number it has seen before, and the developer's PC uses the same sandbox.
	"${demo[@]}" exec -T db sh -c 'psql -q --single-transaction -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null <<'SQL'
TRUNCATE django_session;
DELETE FROM mfa_authenticator;
DELETE FROM notify_notificationoutbox;
DELETE FROM notify_telegramlink;
SELECT setval('orders_order_number_seq', 1000000 + (extract(epoch FROM now() - timestamptz '2027-01-01') / 60)::bigint);
SQL
	"${demo[@]}" run -T --rm --no-deps --user root -v "$SEED_DIR:/seed:ro" web \
		sh -c 'tar -xzf /seed/media.tgz -C /data/media && chown -R 999:999 /data/media' </dev/null
	echo ready >"$STATE"
}

start() {
	[ "$(state)" = ready ] || { echo "The last load did not finish: run reset." >&2; exit 1; }
	"${demo[@]}" up -d --remove-orphans --wait --wait-timeout 180 web tick watchdog caddy </dev/null
	"${demo[@]}" restart caddy </dev/null
	test_customer
	"${demo[@]}" ps
}

# The test buyer of the shop. Email and password are in `.env.customer` (two words on one line).
test_customer() {
	[ -s .env.customer ] || return 0
	local email password
	read -r email password <.env.customer
	"${demo[@]}" exec -T web python manage.py create_demo_customer --email "$email" --password "$password" </dev/null 2>/dev/null
}

case "${1:-}" in
setup)
	[ "$(state)" != ready ] || { echo "Already set up: use update or reset." >&2; exit 1; }
	[ -e .env ] || write_secrets # a setup that stopped halfway goes on with the same secrets
	"${demo[@]}" build web </dev/null
	[ -s "$SEED_DIR/seed.dump" ] || make_seed
	load_seed
	start
	;;
update)
	git pull --ff-only
	"${demo[@]}" build web </dev/null
	start
	;;
reset)
	load_seed
	start
	echo "The demo is back to its first state. PayPal keys stay as they were."
	;;
*)
	echo "Usage: $0 setup | update | reset" >&2
	exit 2
	;;
esac
