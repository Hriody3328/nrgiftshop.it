# Deploy runbook: the VPS (Contabo, 173.249.14.4)

_Last checked: 2026-12-17 (first deploy). Decision: [D0010](../decisions/0010-server-layout-edge-proxy.md). Server facts: `.x/.memory/vps.md`._

The shop runs at **https://173.249.14.4** (bare IP, no domain yet). It has a real Let's Encrypt IP certificate. The checkout is closed (`ORDERS_CHECKOUT_OPEN=False`), so the client can browse the shop and use the whole portal.

## Layout on the server
| Path | What |
|---|---|
| `/srv/edge/` | Shared edge proxy (compose project `edge`, Caddy 2.11). It is the only container that publishes 80/443. Source: `deploy/edge/` in this repo. |
| `/srv/edge/sites/nrgift.caddy` | Site file for this app: `https://173.249.14.4` → `nrgift-app:80` |
| `/srv/apps/nrgift/` | A git clone of this repo (read-only GitHub deploy key `~deploy/.ssh/github_nrgift`, host alias `github-nrgift`). |
| `/srv/apps/nrgift/.env`, `.env.db` | Secrets (mode 600, git-ignored). Generated on the server; never copy them off it. |
| `/srv/backups/nrgift/` | Database dumps: nightly, plus one before each update. The newest 14 are kept. |
| `/srv/backups/nrgift-initial-import/` | The dev DB dump and media archive used for the first import (2026-12-17). |

- **App compose project** `nr-gift-shop`:
  - Services: `caddy` (app-level, plain HTTP on the `edge` network, alias `nrgift-app`), `web` (gunicorn), `tick`, `watchdog`, `db` (Postgres 17) and the one-shot `static-sync`.
  - Command: `docker compose -f docker/compose.prod.yml -f docker/compose.edge.yml …` (run from `/srv/apps/nrgift`).
- **Docker networks:** `edge` is external and shared by all apps. Each app project also has its own default network.

## Everyday commands (as `deploy`, from a PC that has the SSH key)
```bash
ssh -i ~/.ssh/nrgiftshop_vps -o IdentitiesOnly=yes deploy@173.249.14.4
cd /srv/apps/nrgift
C="docker compose -f docker/compose.prod.yml -f docker/compose.edge.yml"
$C ps                       # state
$C logs --tail 100 web      # app log (gunicorn access log has no query strings)
$C restart web              # restart the app
/srv/apps/nrgift/deploy/backup-local.sh manual   # a dump right now
```

## Update to the latest `main`
1. Commit and push to `main` from your PC.
2. Run the update on the server:
   ```bash
   ssh -i ~/.ssh/nrgiftshop_vps -o IdentitiesOnly=yes deploy@173.249.14.4 /srv/apps/nrgift/deploy/update.sh
   ```
   It does these steps in order:
   - dumps the database (`…-pre-deploy.dump`);
   - runs `git pull --ff-only`;
   - runs `up -d --build` (`web` runs `migrate` on start);
   - restarts the app's Caddy (its config files are single-file bind mounts and would stay stale otherwise);
   - prunes old images.

   It prints the rollback command at the end.

**Rollback:**
1. Run `git checkout <old sha>`, then `$C up -d --build`.
2. If a migration ran, restore the pre-deploy dump (see "Restore").
3. Run `git checkout main` again.

## Backups
- **Nightly dump.** Cron (`crontab -l` as deploy) runs `15 3 * * * /srv/apps/nrgift/deploy/backup-local.sh nightly`. Server time is Europe/Berlin.
- **Not backed up yet:**
  - product photos (volume `nr-gift-shop_media_public`);
  - anything off the server.

  plan-015 brings the restic + Google Drive backup from plan-001 (`docker/backup.sh`, profile `backup`).
- **Restore a dump** (stops the app; the database is replaced):
  ```bash
  $C stop web tick watchdog caddy
  $C exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
  $C exec -T db sh -c 'pg_restore --no-owner --no-acl --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < /srv/backups/nrgift/<file>.dump
  $C up -d
  ```
  The extensions `btree_gist` and `pg_trgm` come back with the dump.

## Logins
- The client logins are the owner `admin` and one staff user.
- Their passwords were generated on 2026-12-17. They live only in `.x/.tmp/vps_logins.txt` on the PC that deployed, which is git-ignored.
- **To set a new password:**
  ```bash
  $C exec web python manage.py shell -c "from django.contrib.auth import get_user_model as g; u=g().objects.get(username='admin'); u.set_password(input('new password: ')); u.save()"
  ```
  Use `-T` only when you pipe the password in. Never put a password in a shell argument.

## HTTPS certificate (bare IP)
- Let's Encrypt issues IP certificates only with the `shortlived` profile, which lasts about 6–7 days. Caddy renews it on its own.
- The edge Caddyfile sets `default_sni 173.249.14.4`, because a browser that opens an IP sends no SNI.
- To check it: `echo | openssl s_client -connect 173.249.14.4:443 2>/dev/null | openssl x509 -noout -issuer -dates -ext subjectAltName`
- **Never delete the edge volumes** `edge_caddy_data` / `edge_caddy_config`. Let's Encrypt allows only 5 certificates per identical name set per 7 days.
- After editing a site file, run:
  ```bash
  cd /srv/edge && docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
  ```

The test site (`demo.nrgiftshop.it`) is described in [demo.md](demo.md).

## Add another app to this server
1. Clone it to `/srv/apps/<name>`. Give it its own `.env` and its own DB container and volumes.
2. Its web-facing container joins the external network `edge` with a unique alias and publishes **no** ports.
3. Add `/srv/edge/sites/<name>.caddy`, which reverse-proxies to `<alias>:<port>`. Only one app can own the bare IP. Others need a domain, a host name such as `app.173-249-14-4.sslip.io`, or a port.
4. Reload the edge Caddy (command above). Keep a copy of the site file in that app's repo.

## Going live on the domain (plan-015)
1. The shop goes live on `nrgiftshop.it` and the staff portal on `portal.nrgiftshop.it`, together: follow [domains.md](domains.md) for DNS, the edge file, `.env` and the webhooks. The short version:
2. Copy `deploy/edge/sites/nrgift-domain.caddy.example` over `/srv/edge/sites/nrgift.caddy`.
3. In `.env`, set `SITE_URL=https://nrgiftshop.it`, `PORTAL_URL=https://portal.nrgiftshop.it`, `ALLOWED_HOSTS=nrgiftshop.it,portal.nrgiftshop.it` and remove `CSRF_TRUSTED_ORIGINS`.
4. Run `$C up -d`, then reload the edge.
5. Decide whether to start from an empty database. The preview data is a copy of the dev DB.

## Copy the catalogue into the fresh database (plan-015 C5)
Do this **before** anybody types shop settings, fees, postcodes or page drafts on the server. The import refuses when it finds some.

1. On the PC with the approved catalogue (the office PC, owner's answer Q3). It only reads the database:
   ```bash
   .venv/Scripts/python manage.py export_release_copy ../release-copy-1
   ```
   - It prints the products it copied and the ones it left out: the owner checks that list.
   - Demo products stay out. Options: `--with-demo`, `--skip-product ID` (repeat), `--with-suppliers`.
   - It names the categories left without a product. Hide or delete them after the import, or the menu shows empty lists.
2. Copy the folder to the server, then into the `web` container:
   ```bash
   scp -i ~/.ssh/nrgiftshop_vps -r ../release-copy-1 deploy@173.249.14.4:/tmp/
   # on the server
   $C cp /tmp/release-copy-1 web:/tmp/release-copy-1
   $C exec -u root web chmod -R a+rX /tmp/release-copy-1
   ```
3. Try it, then load it. Both stop with a reason when the database is not fresh, a file is damaged or the migrations differ:
   ```bash
   $C exec web python manage.py import_release_copy /tmp/release-copy-1 --dry-run
   $C exec web python manage.py import_release_copy /tmp/release-copy-1
   ```
   A failed run leaves the database as it was. If the process is **killed** halfway, pictures can stay in the media folder and the next run says "already on this server": delete those files first.
4. Delete the folder in all three places: it holds the shop's own costs (and suppliers when chosen).
5. Then the owner fills in the company data, publishes the pages and banners, and enters the opening stock.

These commands were tested on a test database on Windows (2026-12-31), **not** yet in the Linux container: the `--dry-run` is that test.

## Not set up yet (the preview works without them)
- **Email.** No SMTP credentials, so mails are queued and fail. To turn it on, add `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` (Gmail app password) to `.env`, then run `$C up -d`.
- **Other keys:** Telegram bot, Sentry, PayPal and Google sign-in (`CUSTOMER_ACCOUNTS_ENABLED=False`).
- **Sendcloud.** Its keys and the webhook URL are in [sendcloud.md](sendcloud.md). Without keys the label button is hidden and manual tracking works.
- **`OWNER_ALERT_EMAIL`** is the placeholder `owner@example.it`. Set the real address.

## How the first deploy was done (2026-12-17), for a rebuild from scratch
1. **Docker Engine.** Installed from Docker's apt repository (`docker-ce`, `docker-compose-plugin`). Docker 29.10, Compose v5.8.
   - `/etc/docker/daemon.json` rotates logs (20 MB × 5).
   - `deploy` is in the `docker` group.
2. **Edge network and folders.** Ran `docker network create edge` and created `/srv/{edge/sites,apps,backups}`, owned by deploy.
3. **Repo access.**
   - Created a deploy key: `ssh-keygen -t ed25519 -f ~/.ssh/github_nrgift`.
   - Added `Host github-nrgift` to `~/.ssh/config`.
   - Compared GitHub's host key with `gh api meta`, then added the key read-only: `gh repo deploy-key add … -R Hriody3328/nrgiftshop.it`.
4. **Clone and secrets.** Ran `git clone git@github-nrgift:Hriody3328/nrgiftshop.it.git /srv/apps/nrgift`, then wrote `.env` / `.env.db` with `python3 -c "import secrets…"` (mode 600).
   - `.env` keys: `SECRET_KEY`, `DATABASE_URL` (host `db`), `ALLOWED_HOSTS`, `SITE_URL`, `IP_HASH_SALT`, `OWNER_ALERT_EMAIL`, `PICKUP_PIN_KEY`, `ALLAUTH_TRUSTED_PROXY_COUNT=1`, `ORDERS_CHECKOUT_OPEN=False`, `CUSTOMER_ACCOUNTS_ENABLED=False`.
5. **Build.** Ran `$C build web` (about 70 s).
6. **Import the data.**
   1. Ran `$C up -d db`, then `pg_restore --no-owner --no-acl --exit-on-error` of the dev dump. This has to happen before `web` starts, because `web` runs `migrate`.
   2. Ran `truncate django_session`.
   3. Extracted the media archive into `/data/media` through `$C run --rm --no-deps --user root … web`, then ran `chown -R 999:999`.
7. **Start.** Ran `$C up -d`. Then copied `deploy/edge/*` to `/srv/edge` and ran `docker compose up -d` there. The certificate was issued in under 30 s.
8. **Passwords and cron.** Set new passwords through `manage.py shell`, with the code on stdin. Installed the cron line.

**Gotchas met:**
- `crontab -l | grep -v` exits 1 on an empty crontab, so do not run it under `set -e`.
- A first `docker compose exec -T` in the same SSH command eats the stdin meant for the second one.
- `docker compose cp` writes files as root.
- A bare `respond` in a Caddyfile sorts after `handle`, so it never fired.
