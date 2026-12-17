# 0010: One server, many apps: a shared edge proxy plus one compose project per app

_Status: **accepted** · 2026-12-17 · Runbook: [ops/deploy.md](../ops/deploy.md) · Related: plan-001 (Docker files), plan-015 (go-live)_

## Context
- The owner wants the client to see the work on the Contabo VPS before the domain is live, on the server's IP.
- More apps may run on the same server later.
- plan-001 wrote a production compose file (`docker/compose.prod.yml`) in which the app's own Caddy publishes ports 80/443. That leaves room for only one app per server.

## Decision
- **Edge proxy.** A single Caddy container in its own compose project (`/srv/edge`, source in `deploy/edge/`) is the only thing that publishes 80/443.
  - It terminates HTTPS for every app.
  - Each app has one site file in `/srv/edge/sites/<app>.caddy`.
- **One compose project per app** (`/srv/apps/<app>`, a git clone).
  - Each app has its own database, volumes and `.env` files.
  - It publishes no ports. It joins the external docker network `edge` under one alias.
  - For this app the network is added by the override `docker/compose.edge.yml`, which also swaps in `docker/Caddyfile.edge`. The app's Caddy keeps serving static/media and its access-log rules, over plain HTTP behind the edge.
  - The app's site config lives once, in `docker/app.caddy`. Both modes import it:
    - with a domain and own HTTPS: `docker/Caddyfile`;
    - behind the edge: `docker/Caddyfile.edge`.
- **Bare IP, no domain.**
  - The app is served at `https://173.249.14.4` with a Let's Encrypt IP certificate. IP certificates must use the short-lived profile (about 6 days), and Caddy renews it on its own.
  - The edge sets `default_sni` to the IP, because browsers that open an IP send no SNI.
  - Only one app can own the bare IP. Later apps get a domain or a host name (or a port).
- **Deploys** run on the server from git:
  - `deploy/update.sh` dumps the DB, pulls `main`, rebuilds and restarts;
  - `migrate` runs when `web` starts;
  - `deploy/backup-local.sh` keeps 14 local dumps (nightly by cron).

## Rejected alternatives
| Alternative | Why not |
|---|---|
| Each app publishes its own 80/443 | Two apps cannot both own 443. |
| Plain HTTP on the IP | Production cookies are `Secure`, so login would not work. It also exposes passwords on the wire. |
| `nip.io` / `sslip.io` host names | Supports many apps by name. The owner chose the bare IP. It is still an option for a second app. |
| One shared Postgres for all apps | Tighter coupling, and harder upgrades and restores per app. The server has plenty of RAM (11 GB). |
| CI builds images, the server pulls | More moving parts (registry, tokens) for a single server. Revisit in plan-015. |

## Consequences
- **Adding an app:**
  - clone it to `/srv/apps/<name>`;
  - attach it to the `edge` network with an alias;
  - add `/srv/edge/sites/<name>.caddy`;
  - run `caddy reload`.
- **Let's Encrypt limit.** It allows 5 certificates per identical name set per 7 days. The edge volumes `caddy_data` / `caddy_config` must survive restarts and updates.
- **Going live (plan-015).** Change `sites/nrgift.caddy` to the domain names (normal certificates), then `SITE_URL`, `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` in `.env`. The restic + Google Drive backup from plan-001 replaces or joins the local dumps.
