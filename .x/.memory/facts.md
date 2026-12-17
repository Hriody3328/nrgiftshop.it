# Project facts

Conventions, gotchas and decisions learned while working. One bullet each, newest first.

- 2026-12-17: Caddy: a bare `respond @m 404` sorts AFTER `handle` blocks, so it never fires when a catch-all `handle` exists; wrap it as `handle @m { respond 404 }`. Single-file bind mounts keep the old inode after `git pull`: restart the container (deploy/update.sh does).
- 2026-12-17: Over SSH, the first `docker compose exec -T` in one remote command eats the stdin meant for a later one; give earlier commands `</dev/null` or run them separately. `crontab -l | grep -v x` exits 1 on an empty crontab (breaks under `set -e`).
- 2026-12-17: Prod settings require SITE_URL (https) and PICKUP_PIN_KEY (>= 16 chars) at import time: the Docker build stage passes dummies for both (it did not build before).
- 2026-12-17: Order numbers are `NR-YYYY-NNNNNN+`: the sequence is global and never reset, so tests reach 7 digits. Regexes and URL converters must use `\d{6,}`, never `\d{6}`.
- 2026-12-17: Tests that migrate an app backwards must `call_command("migrate")` for ALL apps in `finally`, or later tests miss tables (e.g. `fulfilment_shipment`). Create the rows they need before migrating down (the ORM at an old migration state breaks).
- 2026-12-17: Transactional (`transaction=True`) fulfilment tests flush ShopSettings: fixtures that place orders there must depend on `shop_ready`.
- 2026-12-17: allauth 65.23.1 re-auth stores a POST that hit the password wall in the session and replays it after ANY later password for the same `next` path; a later GET does not clear it. Re-auth-gated portal forms carry `apps/portal/orders/formage.py` tokens (refused when older than 15 min or issued before the session's latest authentication record, `allauth.account.authentication.get_authentication_records`).
- 2026-12-17: e2e plan-008 ops seed: `tests/e2e/ops_seed.py` (staff `e2e-ops-staff@example.it` / `E2e-Ops-Staff-Pass-12345`); Lighthouse portal login `.x/.tmp/lh/login_portal.py <out.json> [email] [password]`. Lighthouse perf on this PC drops to ~70 when other work runs: measure on an idle machine.
- 2026-12-16: Agents running pytest in parallel must each get their own `TEST_DB_NAME`: two runs sharing one test DB break the `transaction=True` tests (`test_races`, `assert not self._finalizers`). Run the final full suite alone (about 8.5 min on a quiet machine, 20+ min when loaded).
- 2026-12-16: Storefront `templates/storefront/base.html` renders Django messages once (`ul.flash-msgs`, `role="status"`); page templates must not include messages again.
- 2026-12-16: Google OIDC (checked 2026-12-16): `prompt` is documented only as none|consent|select_account (no `login`), `max_age` is not documented, `auth_time` comes only when requested through `claims`. allauth keeps neither `auth_params` nor `action` in the OAuth state (they come from the query string).
- 2026-12-16: allauth 65.23.1: `clean_username(None)` raises TypeError, so customer sign-up sets `username=""` in `populate_user` and None in `save_user`; `{% provider_login_url %}` raises when no Google app is configured (guard with `GOOGLE_OAUTH_CONFIGURED`).
- 2026-12-16: Tests that need orders AND payments (or several upper apps) live in `apps/payments/tests/` (import-linter layers also cover tests).
- 2026-12-16: e2e customer (plan-007): `.x/.tmp/seed_customer.py` seeds `e2e-customer@example.it` / `E2e-Customer-Pass-12345` (+ owner `E2e-Owner-Pass-12345`); pass `E2E_CUSTOMER_EMAIL/PASSWORD` to pytest. Lighthouse with a customer session: `.x/.tmp/lh/login_customer.py <out.json>` then `--extra-headers=<out.json>`.
- 2026-12-16: The e2e settings have PayPal configured (dummy keys, fake client): an A order ends on "Ordine ricevuto" with the pay section. The "Pagamento non ancora disponibile" page is only covered by unit tests.
- 2026-12-16: A PostToolUse formatter hook runs ruff after each edit and deletes an import that is not used yet: add an import and its first use in the same edit.

- 2026-12-16: Any page with a POST form must send `Referrer-Policy: same-origin` (header AND `<meta name="referrer">`), never `no-referrer`: browsers then post `Origin: null` and Django CSRF answers 403. The Django test client sends no Origin, so only a real-browser e2e catches it (hit twice: plan-005 storefront, plan-006 portal QR collect).
- 2026-12-16: sentry-sdk is 3.x: `send_default_pii` no longer exists and an unknown `init()` option is a TypeError at start-up. Privacy is set with `data_collection=` (`config/logging_filters.SENTRY_DATA_COLLECTION`); `tests: test_prod_starts_with_sentry_on`.
- 2026-12-16: This PC has no `uv` on PATH: use `.venv/Scripts/python -m pytest`, `.venv/Scripts/ruff|mypy|lint-imports`. A scratch uv for `uv lock` is in `.x/.tmp/uvtool/bin/uv.exe`; polib for .po/.mo in `.x/.tmp/pylib`.
- 2026-12-16: Never run `npx @playwright/mcp install-browser` here: its clean-up deleted this project's Playwright Chromium (1255). Restore with `.venv/Scripts/python -m playwright install chromium`. pytest e2e can also use system Chrome: `--browser-channel chrome`.
- 2026-12-16: e2e PayPal: `.x/.tmp/e2e_settings.py` uses the FAKE client with merchant id `E2EDUMMYMERCHANT`, but the fake answers with `MERCHANT123`, so the gate (rightly) refuses its captures. Seed scripts that pay through the gate must set `settings.PAYPAL_MERCHANT_ID = integrations.paypal.fake.DEFAULT_MERCHANT_ID` (see `.x/.tmp/seed_portal.py`).
- 2026-12-16: Do not assert "a number is absent" on JSON that also carries row ids (id 250 contains "50"): ids depend on how many rows earlier tests created.
- 2026-12-16: Selectors that take a `lang` argument must translate inside `translation.override(lang)`. A bare `gettext` follows the active language and breaks once the msgid gets a translation.

- 2026-12-14: Storefront footer is the one storefront exception to 44 px (owner wants it compact): link rows 28 px (36 px in the phone accordion); the e2e checker allows 24 px in the footer at every width (footerMinTap). Max 5 links per column, then "View all".
- 2026-12-14: Parallel test runs need their own DB: `TEST_DB_NAME=<name> uv run pytest ...` (config/settings/test.py reads it from os.environ). No pytest-xdist installed.
- 2026-12-14: e2e (port 8001, DB nrgift_e2e_run): `PYTHONPATH=".x/.tmp;."` (both, else `config` is not found), clear RateBucket rows first, pass E2E_OWNER_PASSWORD from .x/.tmp/e2e_pw.txt. Portal login flakes = rate buckets; re-run after clearing.
- 2026-12-14: `ratelimit.check_all` hits every scope. Check per-client scopes first and hit a shared/global scope only when they allow, or one client fills the shared bucket.
- 2026-12-14: The DB forbids an active variant without a price (CHECK cat_variant_active_needs_price). Do not code for that state.
- 2026-12-14: Number inputs in templates: use `floatformat:"-2u"` (unlocalised); Italian "12,50" is dropped by `<input type=number>`.
- 2026-12-09: User requires SOLID coding (D0008) and everything mobile friendly (D0009); both are in CLAUDE.md §6a and must shape every plan (files per layer, phone layout per page, ui-verifier at 360/390/768/1280).
- 2026-12-09: Git remote `origin` = https://github.com/Hriody3328/nrgiftshop.it, branch `main` tracks origin/main. The user allowed pushing to this repo; still commit only when asked.

- 2026-12-09: Interview round 2 decisions live in docs/BRD/00-overview.md §6.1 (Q17–Q33). Key: variants per D0007 (stock/lots/reservations on Variant), Telegram for staff alerts (not Instagram: IG API only messages users within 24h), AI chat bot read-only at launch (plan-016), no commit until all plans written.
- 2026-12-09: Project is self-contained. Root CLAUDE.md holds the rules; memory lives in .x/.memory (global auto memory disabled via .claude/settings.json `autoMemoryEnabled: false`); scratch in .x/.tmp; local artifacts in .x/.artifacts.
- 2026-12-09: Skills/agents copied into .claude/. Claude Code docs: a personal (~/.claude) skill with the same name WINS over the project skill, while project agents win over user agents. The project x-init differs (does not ignore .x/) — x-init is already done; never re-run the global one here.
- 2026-12-09: .x/ is tracked in git (only .x/.tmp/ ignored) so another PC resumes from the repo.
- Design source of truth: web-demo-templates/ (v4). Reuse its CSS as-is; tokens in assets/css/style.css :root.
- Hard rule: order cannot be Delivered with balance > 0 (BRD 02 §2).
- 2026-12-09 plan-001 owner decisions: Django 6.1 → 6.2 LTS; off-site backup = owner's Google Drive (restic encrypted, rclone); Sentry EU free; UptimeRobot free; GDPR delete = anonymise; customer session 7 days, staff 12 h idle.
- 2026-12-09 plan-001 built: Django 6.1 uses MAILERS (EMAIL_BACKEND deprecated); admin = OwnerAdminConfig in apps/accounts/admin_config.py; tick registry in apps/core/tick_registry.py (apps register in AppConfig.ready); /healthz (public, status only) vs /healthz/live (Docker); prod requires SECRET_KEY, DATABASE_URL, ALLOWED_HOSTS, IP_HASH_SALT, OWNER_ALERT_EMAIL; prod secrets split .env / .env.db / .env.backup.

- 2026-12-15: `Referrer-Policy: no-referrer` on a page with a POST form makes browsers send `Origin: null`, and Django's CSRF origin check returns 403. Use `same-origin` on form pages; keep `no-referrer` only for responses whose URL carries a secret (e.g. the `?t=` token redirect). Django's test client sends no Origin, so only a browser e2e catches this.
- 2026-12-15: the shop grid is inside the GET filter form `#shop-filters`; never nest a `<form>` in a shop card (the browser drops it). Use an `hx-post` button with `hx-vals`.
- 2026-12-15: htmx validates a `<form>` before an hx request. For a live re-quote with empty required fields, put hx-post on a non-form element with `hx-include="#form"`.
- 2026-12-15: storefront htmx-config sets `attributesToSettle` without `style` (CSP style-src 'self').
