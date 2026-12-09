# Plan 001 — Project setup
Status: planned (v1.2, reviewed, owner decisions P1–P6 answered, awaiting final approval) · Created: 2026-12-09 · Requirement: [ROADMAP M1](../ROADMAP.md) · BRD [00](../BRD/00-overview.md), [06](../BRD/06-non-functional.md), [08 §6](../BRD/08-menus.md) · Decisions [D0001](../decisions/0001-stack-django-templates-htmx.md), [D0002](../decisions/0002-i18n-browser-detect.md), [D0005](../decisions/0005-customer-auth-google-first.md), [D0008](../decisions/0008-solid-coding-principles.md), [D0009](../decisions/0009-mobile-first.md) · Architecture [overview of tables](../architecture/data-model.md)

## Goal and acceptance criteria
A running, empty-but-real skeleton on which every later plan is built: the site and the portal start in IT/EN, look like the demo, staff can log in on a phone, everything important is logged, alerts can be sent, and all quality and mobile checks run in CI. **No shop features** (products, cart, orders) yet.

### Functional
| # | Criterion |
|---|---|
| F1 | `docker compose up` starts the app + PostgreSQL + a local mail catcher on any PC with only Docker and git. One command loads the dev setup (`make dev` or `just dev`). |
| F2 | `/` redirects to `/it/` or `/en/` from the browser's `Accept-Language` (Italian default), using Django's own `LocaleMiddleware` + `i18n_patterns` (no custom redirect view). A manual IT / EN switch sets the language cookie, which wins from then on. The **portal** is outside `i18n_patterns`: it uses `User.language`, switched from the portal top bar (BRD 08 §6). |
| F3 | Storefront **base layout** from the demo: header, mobile menu, footer, cookie bar, CSS as in `web-demo-templates/` (CSS reused as-is). Inline `<script>` and `style="…"` from the demo move into static files / CSS classes, and the Google fonts (Inter, Playfair Display) are **self-hosted** (no Google CDN: GDPR and CSP). A placeholder home page shows the layout in both languages. Real pages come in plan-003. |
| F4 | **Custom `User`** (email login, `role` owner / staff / customer) exists from the first migration. A management command creates the first owner. |
| F5 | **Portal shell** at `/portal/`: login (email + password), logout, change password, optional TOTP 2FA (`allauth.mfa`). Bottom bar on phone, grouped sidebar on desktop (BRD 08 §6). Menu items exist as empty pages, shown or hidden by role. allauth is mounted **once** at `/accounts/` (the Google redirect URI in plan-007 depends on it); the portal pages use allauth views inside the portal layout. **Public signup is closed** until plan-007. |
| F6 | **Activity log**: `log_activity()` service + `ActivityLog` table, append-only (DB trigger blocks UPDATE / DELETE). Login, logout, failed login and user changes are logged. Users are never hard-deleted: GDPR delete = anonymise (plan-007), so the log keeps its `actor` link (`on_delete=PROTECT`). |
| F7 | **Notifications**: `NotificationOutbox` + `notify()` service. Email through SMTP (Gmail in prod, mail catcher in dev), rendered in the row's language (`translation.override`), HTML + plain-text parts. Telegram through a bot adapter. Staff link Telegram in the portal (deep link with a one-time code, 10 min; the bot reads `/start <code>` by **polling** `getUpdates` from the tick, no public webhook). Telegram failure → email fallback. |
| F8 | **Periodic job**: `shop_tick` command run every minute by a small **loop container** (`while true; do shop_tick; sleep 60; done`). It takes a PostgreSQL advisory lock (`pg_try_advisory_lock`) so two runs never overlap. A task registry holds, per task, `name`, `every`, `max_age` (stale after) and `timeout`; each task writes its own `JobRun` row. plan-001 registers `send_outbox`, `telegram_poll` and `prune_jobruns` (keep 14 days); later plans register theirs. |
| F9 | **Watchdog** (separate container, own loop every 2 min): when any registered task has no ok `JobRun` within its `max_age` (default 10 min), it alerts the owner by calling the **mail and Telegram adapters directly**, not through the outbox (which needs the tick). One alert per incident, one "recovered" message, state in `core.WatchdogIncident`. |
| F10 | `/healthz`: **200** when DB is reachable and no task is stale, **503** otherwise (body lists only `db` and stale task names, no secrets, no versions). Used by Docker healthchecks and an outside uptime monitor (catches a dead VPS, which the watchdog cannot). |
| F11 | **Integration adapters** (D0008): `integrations/mail`, `integrations/telegram` with a `Protocol`, a real client and a fake for tests. Other adapters (`paypal`, `sendcloud`, `ai`, `google`) are created by their own plans under `integrations/` (plan-006 v2.2 moves its PayPal client there). |
| F12 | **Storage**: two media stores. Public media (product images) served by Caddy. **Private** media (labels, return photos, receipts) outside the web root, served only through a permission-checked view. Uploads: image types by content check, SVG refused, safe `Content-Type`, size limit. |
| F13 | Production Docker setup for the EU VPS: Caddy (HTTPS) → gunicorn Django, PostgreSQL, `tick` and `watchdog` containers, public + private media volumes, nightly DB + media backup, **encrypted (`restic`) and copied off the VPS to the owner's Google Drive (`rclone`)**, kept 30 days (BRD 06), restore script tested (P2). Not deployed in this plan (deploy is plan-015), but it builds and starts locally. |
| F14 | Django admin at a non-default path, owner only, read-only by default (daily work happens in the portal). Admin login goes through the portal (allauth) login, so the rate limit and 2FA apply. |
| F15 | `README.md` "Start on a new PC" in 5 steps, matching `CLAUDE.md` §2. |

### Quality (SOLID, D0008)
| # | Criterion |
|---|---|
| Q1 | Layout: `config/` (settings per env), `apps/<app>/` with `models.py`, `services.py`, `selectors.py`, `views/`, `tests/`; `integrations/<service>/`; `templates/`, `static/`, `locale/`. Shared helpers in `apps/core/` (`money.py`: Decimal, 2 places, `ROUND_HALF_UP`; used by plan-005). |
| Q2 | `ruff` (lint + format), `mypy` on `apps/*/services.py`, `apps/*/selectors.py` and `integrations/`, `import-linter` contracts. **App direction for plan-001:** `core` ← `audit` ← `accounts` ← `notify` ← `portal` / `storefront` (`audit` refers to the user only through `settings.AUTH_USER_MODEL`, and `accounts` calls `audit.log_activity`). No module outside `integrations/` imports `requests`, `smtplib` or an SDK. All green. |
| Q3 | `pytest` + `pytest-django` against **PostgreSQL** (not SQLite), coverage report. `manage.py makemigrations --check` and `check --deploy` (prod settings) in CI. |
| Q4 | GitHub Actions runs lint, types, imports, tests, migrations check, `docker compose config` and a prod image build on every push and pull request. Playwright mobile tests on every pull request; Lighthouse on pull requests and nightly. |

### Mobile (D0009)
| # | Criterion |
|---|---|
| M1 | Base layout and portal shell pass at **360 / 390 / 768 / 1280 px**: no horizontal scroll, tap targets ≥ 44 px, inputs ≥ 16 px, no console errors (Playwright, screenshots as CI artifacts). |
| M2 | Lighthouse mobile on the placeholder home and portal login: Performance ≥ 85, Accessibility ≥ 90. |

### Security
| # | Criterion |
|---|---|
| S1 | Secrets only from environment / `.env` (never in git; `.env.example` lists every key the settings read, with dummy values). App refuses to start in prod if a required secret is missing. |
| S2 | Prod: HTTPS only, HSTS, secure + HttpOnly + SameSite cookies, CSRF trusted origins, `X-Frame-Options DENY`, `Referrer-Policy`, **Content-Security-Policy** (Django 6 built-in) with no `unsafe-inline` / `unsafe-eval` for scripts; HTMX set to `includeIndicatorStyles=false`, `allowEval=false`, and `hx-on` is not used. Per-view CSP override available (plan-006 adds the PayPal SDK only on payment pages). `check --deploy` clean. |
| S3 | Login rate-limited (allauth) on a **shared cache** (`DatabaseCache`, so all gunicorn workers count together) using the **real client IP** behind Caddy (trusted-proxy setting). Password validators on. Staff / owner sessions expire after 12 h idle; customers 7 days, set in plan-007 (P6). Owner 2FA available (optional by D8). |
| S4 | Logs and `ActivityLog.data` contain **no PII** (email, phone, address are not logged; user id only). IPs stored as a salted hash. Access logs (Caddy, gunicorn) drop query strings and keep 14 days. `sensitive_post_parameters` on login and password views. |
| S5 | Telegram link codes are one-time, hashed, 10-minute expiry; only portal users can link; updates from unknown chats are ignored. |
| S6 | Admin path not `/admin/`; admin is owner-only; `is_staff` (Django admin flag) is **true only for the owner**, not for staff. |

## Approach (and rejected alternatives)
- **Django 6.1 now, upgrade to 6.2 LTS in April 2027** (recommended, needs owner OK, see "Decision needed"). Reason: Django 6 adds template **partials** (ideal for HTMX), built-in **CSP**, and a Tasks API; 6.1 → 6.2 is one small step, before go-live. Rejected: start on 5.2 LTS (supported to 2028) and later jump 5.2 → 6.2. Python **3.13** (supported by both).
- **uv** for dependencies (`pyproject.toml` + lock file). Rejected: plain pip + requirements.txt (no lock of sub-dependencies).
- **django-allauth** for staff login now and Google login in plan-007, with `allauth.mfa` for TOTP 2FA. Rejected: separate `django-otp`.
- **One `shop_tick` loop container**, not Celery + Redis, and not a systemd timer (does not run inside a container). Django's Tasks API is not needed yet (no production worker built in).
- **Outbox pattern** for notifications: the row is written in the same transaction as the event and sent after commit, so a crash never loses or double-sends an alert. **Exception: the watchdog** sends directly, because it must work when the tick is dead.
- **Telegram by polling** from the tick (no public endpoint, no webhook secret, works the same in dev). Rejected for now: webhook (needs a public HTTPS URL in dev).
- **Docker for dev and prod** so every PC and the VPS run the same thing.
- **Middleware order** (fixed in `base.py`): `SecurityMiddleware` → CSP → `SessionMiddleware` → `LocaleMiddleware` → `CommonMiddleware` → `CsrfViewMiddleware` → `AuthenticationMiddleware` → allauth `AccountMiddleware` → portal language (activates `User.language` under `/portal/`) → audit context → `MessagesMiddleware` → `XFrameOptionsMiddleware`.
- **Database setup:** `TIME_ZONE="Europe/Rome"`, `USE_TZ=True`, `django.contrib.postgres` installed. Case-insensitive email by `UniqueConstraint(Lower("email"))` + lower-casing in the manager (not a citext field). Extensions later plans need (`btree_gist`) are created by the DB init script, because the prod app role may not be allowed to.
- `SITE_URL` setting for links in emails and Telegram messages sent from the tick (no request there).

## Work packages (non-overlapping files)
Order: **WP0 → WP3 → (all others in parallel)**.

| WP | Files it owns | Content |
|---|---|---|
| **WP0 Skeleton** | `manage.py`, `config/settings/{base,dev,test,prod}.py`, `config/{urls,wsgi,asgi,env}.py`, every `apps/<app>/{__init__,apps}.py` and empty `apps/<app>/urls.py` | All apps registered (`core, audit, accounts, notify, portal, storefront`), URL roots (`i18n_patterns` for the site; plain `/portal/`, `/accounts/`, `/healthz`, admin path), middleware order, security headers + CSP, cache, logging without PII, Sentry (EU, no PII, env DSN), i18n, time zone, storages, env loading with required-key check |
| **WP1 Tooling** | `pyproject.toml`, `uv.lock`, `ruff.toml` (or in pyproject), `mypy.ini`, `.importlinter`, `.pre-commit-config.yaml`, `Makefile`/`justfile`, `.env.example`, `README.md` | Dependencies, quality tools, import contracts (Q2), dev commands, start-on-a-new-PC guide |
| **WP2 Docker** | `docker/Dockerfile`, `docker/compose.dev.yml`, `docker/compose.prod.yml`, `docker/Caddyfile`, `docker/db-init.sql`, `docker/backup.sh` (restic + rclone), `docker/restore.sh`, `docker/loop.sh` | Dev: web + postgres + mail catcher. Prod: caddy, web (gunicorn), tick, watchdog, postgres, public + private media volumes, encrypted off-site backup, log retention |
| **WP3 Accounts** | `apps/accounts/{models,managers,services,selectors,admin,permissions,middleware}.py`, `apps/accounts/management/commands/create_owner.py`, `apps/accounts/migrations/0001_initial.py` | Custom `User`, roles, `require_role` decorator / mixin, portal language middleware, owner creation, allauth wiring (account + mfa, signup closed, staff cannot use social login), password + session rules. **Must be done first after WP0.** |
| **WP4 i18n** | `apps/core/views/language.py`, `locale/it/`, `locale/en/`, `templates/partials/hreflang.html` | Language switch + cookie (same-site `next` only), `hreflang` helper, first `.po` files |
| **WP5 Storefront layout** | `templates/storefront/base.html`, `templates/storefront/partials/{header,mobile_menu,footer,cookie_bar}.html`, `templates/storefront/home_placeholder.html`, `static/storefront/` (demo CSS, JS split into files, logo, self-hosted fonts), `apps/storefront/views.py` | Demo layout as Django templates with `{% translate %}`; no inline scripts or style attributes; placeholder home |
| **WP6 Portal shell** | `apps/portal/{views,menu}.py`, `templates/portal/base.html`, `templates/portal/partials/{bottom_bar,sidebar,topbar}.html`, `templates/portal/{login,home,empty,403}.html`, `static/portal/portal.css`, `static/portal/htmx-setup.js`, `static/vendor/htmx.min.js` | Login / logout / change password / 2FA pages, menu defined as data with role per item, empty pages, HTMX config (CSRF header, CSP-safe settings) |
| **WP7 Audit** | `apps/audit/{models,services,selectors,middleware,signals}.py`, `apps/audit/migrations/*` (with the append-only trigger) | `ActivityLog`, `log_activity()`, request context (actor, ip hash), login / logout / failed-login signals |
| **WP8 Notify + integrations** | `apps/notify/{models,services,selectors,views,tasks}.py`, `apps/notify/migrations/*`, `integrations/{mail,telegram}/{protocol,client,fake}.py`, `templates/emails/{base.html,base.txt}`, `templates/portal/telegram_link.html` | `NotificationOutbox`, `TelegramLink`, `notify()`, outbox sender (SKIP LOCKED, dedupe key, retries, email fallback), Telegram link + `telegram_poll` task |
| **WP9 Core job + health** | `apps/core/{models,tick_registry,services,money,storage}.py`, `apps/core/migrations/*`, `apps/core/management/commands/{shop_tick,watchdog}.py`, `apps/core/views/{health,private_media}.py` | `JobRun`, `WatchdogIncident`, task registry, advisory lock, tick runner, watchdog (direct adapter calls), `/healthz`, private media view, money helper |
| **WP10 CI + tests** | `.github/workflows/{ci,nightly}.yml`, `tests/e2e/test_mobile_layout.py` (Playwright), `lighthouserc.json`, `apps/*/tests/*`, `conftest.py` | All checks; T01–T34 |

## Data / migrations
First migrations on an empty DB (custom User must be in migration 0001):
```text
accounts.User: email (unique on Lower(email)), full_name, role owner|staff|customer, language it|en,
  is_active, is_staff (true only for the owner: Django admin access), date_joined, last_login,
  password (unusable until set)
  + allauth tables (account, mfa) — socialaccount added in plan-007
audit.ActivityLog: actor (FK User, null, on_delete=PROTECT), action, object_type, object_id,
  data (json, no PII), ip_hash, at  (DB trigger: no UPDATE / DELETE)
notify.NotificationOutbox: channel email|telegram, to_user (null), to_address, template, context (json),
  language, status pending|sending|sent|failed, dedupe_key (unique), attempts, next_try_at, locked_at,
  sent_at, fallback_of (FK self, null), created_at
notify.TelegramLink: user (1:1), chat_id (unique, null until linked), link_code_hash, link_code_expires_at,
  linked_at, active
core.JobRun: task (registry name), started_at, finished_at, ok, detail   (index task, started_at; pruned after 14 days)
core.WatchdogIncident: task, opened_at, alerted_at, closed_at   (partial unique: one open incident per task)
cache table (DatabaseCache) via createcachetable
```
> **Architecture change:** `JobRun` and the tick registry move from the `shop` app (plan-005 WP9) to a new `core` app here, because plan-001 already needs the job to send the outbox. plan-005 v2.1 only **registers** its expiry task (with its own `max_age`). plan-006 v2.2 registers reconcile with `max_age = 30 min` and moves its PayPal client to `integrations/paypal/`. `docs/architecture/data-model.md` is updated in the same change.

## API contract
| Method + path | Who | Request → Response |
|---|---|---|
| `GET /` | anyone | 302 → `/it/` or `/en/` (`LocaleMiddleware`: cookie, then `Accept-Language`, then `it`) |
| `POST /i18n/setlang/` | anyone | `language`, `next` (same-site only) → 302, sets the language cookie |
| `GET /healthz` | Docker / uptime monitor | 200 `{"db":"ok","stale":[]}` · 503 when DB down or a task is stale (no secrets, no versions) |
| `/accounts/…` (allauth) | staff / owner | login, logout, password change, 2FA, rendered in the portal layout; signup returns 404 until plan-007 |
| `GET /portal/` and menu pages | staff / owner | HTML; customer → 403 page |
| `POST /portal/telegram/link/` | staff / owner | → page with the deep link `t.me/<bot>?start=<one-time code>` |
| `GET /portal/media/<path>` | per-file permission | private file, or 404 |

## UI (pages, states)
| Page | Phone (360 px) | Desktop |
|---|---|---|
| Storefront placeholder home (IT / EN) | Demo mobile header with menu button, slide-in menu, footer stacked, cookie bar at the bottom | Demo desktop header and footer |
| Portal login | One column, big inputs, "show password", errors under fields | Centered card |
| Portal home (empty) | Top bar (with IT / EN switch) + bottom bar `Home · Orders · + · Stock · More`; "More" opens the full menu as a sheet | Left sidebar groups (BRD 08 §6) + top bar |
| Empty menu pages | Title + "Coming in plan-0xx" | same |
| Telegram link | Big "Open Telegram" button, status linked / not linked, unlink | same |
| 2FA setup | QR + code input + recovery codes download | same |

States: loading (HTMX indicator, buttons disabled on submit), error, empty, not allowed (403 page in the portal layout).

## Risks
| Risk | Mitigation |
|---|---|
| Custom User added late breaks migrations | WP3 right after WP0, migration 0001; a test asserts `AUTH_USER_MODEL` |
| Tick dies and nobody knows | Watchdog sends directly (no outbox) + `/healthz` 503 for an outside uptime monitor |
| Whole VPS dies | UptimeRobot on `/healthz` (P4) + encrypted backups on Google Drive (P2) |
| Google Drive backup quota full or token expired | Backup job reports failure to the owner (Telegram + email); monthly restore test in plan-015 |
| Errors in production go unnoticed | Sentry EU (P3) without PII |
| Django 6.1 → 6.2 LTS upgrade near go-live | One small step; CI runs with deprecation warnings as errors |
| Gmail SMTP daily limit / spam | App password, SPF / DKIM / DMARC in plan-015; mail backend swappable by settings |
| Telegram API down | Outbox retries + email fallback |
| CSP breaks the demo JS or HTMX | Inline code moved to files, HTMX CSP-safe config, T19 checks a page with no CSP violations in the console |
| Windows dev PCs (line endings, paths) | `.gitattributes` LF already set; everything runs inside Docker |

## Verification
```bash
# fresh clone on any PC
cp .env.example .env
docker compose -f docker/compose.dev.yml up -d --build
docker compose -f docker/compose.dev.yml exec web uv run python manage.py migrate
docker compose -f docker/compose.dev.yml exec web uv run python manage.py createcachetable
docker compose -f docker/compose.dev.yml exec web uv run python manage.py create_owner --email owner@example.it

# checks (same as CI)
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run python manage.py makemigrations --check --dry-run
DJANGO_SETTINGS_MODULE=config.settings.prod uv run python manage.py check --deploy
docker compose -f docker/compose.prod.yml config -q && docker build -f docker/Dockerfile .
uv run pytest --cov
uv run pytest tests/e2e -m mobile          # Playwright: 360 / 390 / 768 / 1280
npx @lhci/cli autorun                      # Lighthouse mobile thresholds (PR + nightly)
```
**Tests**
| # | Test |
|---|---|
| T01 | `/` redirects to `/it/` for `Accept-Language: it`, `/en/` for `en-GB`, `/it/` for `fr` |
| T02 | Language cookie wins over `Accept-Language`; `setlang` rejects an off-site `next` |
| T03 | `hreflang` tags for both languages on the placeholder home |
| T04 | User model: email is case-insensitive unique; customer cannot open `/portal/` (403); staff can |
| T05 | Menu items are hidden by role (staff do not see Settings or owner-only reports) |
| T06 | Login rate limit counts across workers (shared cache) and by client IP from the proxy header; failed login is logged without the email in `data` |
| T07 | `ActivityLog` UPDATE and DELETE fail at the DB level; deleting a user with log rows is refused (PROTECT) |
| T08 | 2FA: owner can enable TOTP; login then asks for the code |
| T09 | `notify()` inside a rolled-back transaction sends nothing |
| T10 | Outbox: two concurrent senders never send the same row (SKIP LOCKED); `dedupe_key` blocks a duplicate |
| T11 | Telegram failure creates one email fallback row; retries stop after the limit |
| T12 | Telegram link: happy path links the chat; expired or reused code → not linked; customer user cannot link; unknown chat ignored |
| T13 | Telegram message template contains no address or phone (PII guard) |
| T14 | `shop_tick` runs registered tasks, one failing task does not stop the others, one `JobRun` per task |
| T15 | Second `shop_tick` while one holds the advisory lock exits at once without running tasks |
| T16 | `watchdog` alerts (through the fake adapters, **not** the outbox) when a task is past its `max_age`; only once per incident; one "recovered" message |
| T17 | `/healthz` 200 when all fresh; 503 when a task is stale or DB down; no secrets in the body |
| T18 | Prod settings refuse to start without `SECRET_KEY`, `DATABASE_URL`, `ALLOWED_HOSTS` |
| T19 | `check --deploy` has no warnings with prod settings; CSP header present on storefront and portal; HTMX request works with no CSP violation |
| T20 | Admin is not at `/admin/`, owner-only, read-only; staff have `is_staff = false` |
| T21 | Import contracts: dependency direction holds; no SDK / `requests` / `smtplib` outside `integrations/` |
| T22 | Mobile (Playwright): placeholder home and portal login / home at 360 / 390 / 768 / 1280: no horizontal scroll, tap targets ≥ 44 px, no console errors |
| T23 | Lighthouse mobile thresholds on home and portal login |
| T24 | `create_owner` refuses a second owner without `--force` and logs the action |
| T25 | Email is rendered in the row's language (IT / EN) and has a plain-text part |
| T26 | `.env.example` lists every key the settings read |
| T27 | Staff session expires after 12 h idle |
| T28 | Captured logs during login / notify tests contain no email address |
| T29 | Portal language follows `User.language`; the top-bar switch changes it |
| T30 | Signup is closed (404); staff account cannot log in through a social provider |
| T31 | Private media view: 404 without permission, file with permission; SVG upload refused |
| T32 | `prune_jobruns` removes rows older than 14 days only |
| T33 | `core.money` rounds half up to 2 places |
| T34 | Backup script produces an encrypted file and `restore.sh` restores it into an empty DB (CI job on the prod image) |

**Done when:** a new PC can clone, run the dev commands above and open `/it/`, `/en/` and `/portal/` on a phone-sized window; CI is green on GitHub.

## Owner decisions (answered 2026-12-09)
| # | Question | Answer |
|---|---|---|
| P1 | Django version | **Django 6.1 now → 6.2 LTS (April 2027)**, before go-live. D0001 updated. |
| P2 | Off-site backup target | **The owner's Google Drive.** Nightly `restic` backup (encrypted on the VPS before upload) through `rclone` to a dedicated Drive folder, kept 30 days. Use a separate Google account or a shared folder only for backups, so a problem with the shop mailbox does not touch them. The encryption password is kept by the owner outside the VPS (without it the backup cannot be restored). A failed upload alerts the owner. |
| P3 | Error tracking | **Sentry, EU region, free tier.** `send_default_pii=False`, no request bodies, no cookies; email / phone scrubbed. DSN from env; off in dev and test. |
| P4 | Outside uptime monitor | **UptimeRobot free tier** pinging `https://nrgiftshop.it/healthz` every 5 min; alerts by email + Telegram. Set up in plan-015. |
| P5 | GDPR "delete my account" | **Anonymise**: name, email, phone, addresses wiped, login closed; orders, payments and logs kept (tax law). Built in plan-007. |
| P6 | Customer login session | **7 days.** Staff / owner: 12 h idle. Set in plan-007. |

## Change log
- v1 (2026-12-09): first draft. Versions checked with context7: Django 6.1 current, 5.2 LTS supports Python 3.10–3.14, 6.x supports 3.12+; Django 6 has template partials, built-in CSP and a Tasks API (no production worker); allauth offers Google provider and `allauth.mfa` (TOTP, recovery codes). Exact package versions are pinned at build time.
- v1.1 (2026-12-09): independent architect review applied. Watchdog sends directly (not through the outbox) with `WatchdogIncident` state; `/healthz` returns 503; per-task `max_age` / `timeout`, one `JobRun` per task, advisory lock, pruning, loop container instead of systemd timer. Middleware order and portal language fixed; custom root redirect cut (LocaleMiddleware does it). CSP made workable: demo inline script / style moved out, fonts self-hosted, HTMX CSP-safe config, per-view override. Rate limit on `DatabaseCache` with real client IP. Admin login through allauth; `is_staff` only for the owner. allauth at `/accounts/`, signup closed. `ActivityLog.actor` PROTECT + GDPR = anonymise. Import direction written down. WP0 skeleton added to stop WP overlap. Private media storage. Encrypted off-site backups with tested restore. Telegram by polling (no webhook). Empty PayPal / Sendcloud / AI / Google stubs cut. Settings added: time zone, `SITE_URL`, `contrib.postgres`, `Lower(email)` unique, `core.money`. Emails per language with text part; access logs without query strings. Tests T25–T34 added. Decisions P2–P6 added. **Not checked with context7 yet:** exact Django 6 CSP setting names / per-view decorator, and allauth's trusted-proxy and rate-limit setting names; confirm at build time.
- v1.2 (2026-12-09): owner decisions P1–P6 recorded: Django 6.1 → 6.2 LTS; backups encrypted with restic to the owner's Google Drive via rclone; Sentry EU free; UptimeRobot free; GDPR delete = anonymise; customer session 7 days. D0001 updated.
