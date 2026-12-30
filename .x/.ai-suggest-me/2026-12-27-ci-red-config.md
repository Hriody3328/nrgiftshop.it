**DONE 2026-12-30** (office PC, commits cfeffeb, 6e220fd, 3eb2719): CI green on GitHub.

# GitHub CI has been red on every push since 2026-12-24 (config, not code)

Seen on run 52051193343 (push of 6768dde, 2026-12-27). Ruff, format, mypy, import contracts and
"migrations are up to date" PASS in CI; the run stops before the tests because of three config gaps:

1. `checks` → "Deploy check (prod settings, dummy env)": `ImproperlyConfigured: PICKUP_PIN_KEY must be
   set to a secret of at least 16 characters.` The step's dummy env lacks `PICKUP_PIN_KEY` (and, by the
   next error, probably `IP_HASH_SALT`, `OWNER_ALERT_EMAIL`, `SITE_URL`). Because of it, "Tests with
   coverage" and the e2e job never run.
2. `backup-restore` → migrate the source DB: `Missing required environment variables: IP_HASH_SALT,
   OWNER_ALERT_EMAIL, SITE_URL` (the compose dummy env in the workflow).
3. `docker` → "Caddyfile is valid": `File to import not found: app.caddy` (Caddyfile line 7 imports a
   file that is generated on the server; CI needs a dummy `app.caddy` before `caddy validate`).

**What:** add dummy values for the four variables to the workflow env (ci.yml, the checks step and the
backup-restore compose env) and write a dummy `app.caddy` before the Caddyfile check. Plus the owner
item: add `PICKUP_PIN_KEY=` (and the PayPal keys) to `.env.example`.

**Why:** with CI red, the tests in CI never run, so a real failure on Linux would go unseen.

**Effort:** 30-60 min (workflow only; no app code). Claude may edit `.github/workflows/*.yml`; it may not
read or edit `.env.example` (deny rule), so that line stays the owner's.
