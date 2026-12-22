---
name: vps
description: Production VPS (Contabo) access and hardening state
type: project
---
# Production VPS (Contabo)

- 2026-12-16: Contabo VPS, IP `173.249.14.4`, hostname `vmi3847549`, Ubuntu 24.04.5 LTS, 6 vCPU / 11 GB RAM / 193 GB disk.
- SSH: key-only (password login off via `/etc/ssh/sshd_config.d/00-hardening.conf`; `PermitRootLogin prohibit-password`, `MaxAuthTries 3`). Port 22.
- Users: `root` and `deploy` (sudo NOPASSWD via `/etc/sudoers.d/90-deploy`), both with the key `nrgiftshop-vps`. The cloud `ubuntu` user is password-locked with empty `authorized_keys`.
- The private key lives only on the PC that made it: `C:\Users\Hridoy\.ssh\nrgiftshop_vps` (ed25519, fingerprint `SHA256:4n/2jSYi1lDnB1CvQ3WDOfCj6djbRMiRXXY4Pcc2/ZM`). Another PC needs its own key added to `authorized_keys`; Contabo VNC console is the fallback.
- Host key fingerprint (ED25519): `SHA256:0lpmfCiNpGR7PXHzYdtYSma2UcsP3MxtRKMgFOichSg`.
- Firewall `ufw`: deny incoming except 22, 80, 443. Note for plan-015: Docker-published ports bypass ufw; publish only on 127.0.0.1 behind Caddy.
- `fail2ban` sshd jail (systemd backend): 5 tries / 10 min → 1 h ban. `unattended-upgrades` enabled.
- 2026-12-17: Docker 29.10 + Compose v5.8 installed (Docker apt repo; log rotation in /etc/docker/daemon.json; deploy in group docker).
- 2026-12-17: Layout (D0010, runbook docs/ops/deploy.md): shared edge proxy `/srv/edge` (Caddy 2.11, the only thing on 80/443, external docker network `edge`) + one compose project per app in `/srv/apps/<app>`. NR Gift Shop = `/srv/apps/nrgift` (git clone via read-only deploy key `~deploy/.ssh/github_nrgift`, ssh host alias `github-nrgift`), served at https://173.249.14.4 with a Let's Encrypt short-lived IP certificate (default_sni = the IP). Never delete the edge volumes (LE: 5 certs / 7 days).
- 2026-12-17: Update = `ssh deploy@173.249.14.4 /srv/apps/nrgift/deploy/update.sh` (dump, pull, rebuild, restart). Nightly dump cron 03:15 (server TZ Europe/Berlin) to /srv/backups/nrgift (keep 14). Media is not backed up yet.
- 2026-12-17: Data on the server = copy of this PC's dev DB + media (52 products, 0 orders). Owner `admin` + 1 staff user got new random passwords; they are only in `.x/.tmp/vps_logins.txt` on the PC that deployed (git-ignored). Email (SMTP), Sentry, Telegram, PayPal, Google login not configured; OWNER_ALERT_EMAIL is a placeholder.
- 2026-12-17: At the user's request the owner `admin` got a weak, dev-style password again (value only in `.x/.tmp/vps_logins.txt`). Must be replaced with a strong one before go-live. Set passwords by piping a small script into `docker compose ... exec -T web python manage.py shell` (stdin only, no other `exec -T` in the same ssh command).
- Connect test: `ssh -i ~/.ssh/nrgiftshop_vps -o IdentitiesOnly=yes root@173.249.14.4`.
- Never ask for or store the root password; the owner keeps it for the VNC console.
- 2026-12-22: Deployed `9a80c03` (plan-018 – plan-021) with `deploy/update.sh`, after replacing the VPS DB with a copy of this PC's dev DB (owner's choice: "dev data copy"). Order: push → `backup-local.sh manual` (`/srv/backups/nrgift/nrgift-20261222-102416-manual.dump` = the old VPS DB) → upload the dev dump to `/srv/backups/nrgift-dev-import-20261222/` (sha256 checked) → stop web/tick/watchdog/caddy → dropdb/createdb → `pg_restore --no-owner --no-acl --exit-on-error` → `TRUNCATE django_session` → `update.sh`. After it: `migrate --check` all applied, `check --database default` clean, stock `run_checks()` 0 problems, `convert_overpaid --dry-run` nothing to do. Media was not copied (no dev media file newer than 2026-12-17). **The VPS logins are now the same as this PC's dev logins** (`.x/.tmp/vps_logins.txt` is stale). The old VPS DB only had job-run / activity logs beyond the dev copy.
- Dump the local dev DB without reading `.env`: `PYTHONPATH=. .venv/Scripts/python .x/.tmp/plan021/deploy/dump_dev.py <out.dump>` (takes the DB settings from Django and passes the password to `pg_dump` through the environment). Git Bash rewrites a leading `/` in curl URLs: use `MSYS_NO_PATHCONV=1`.
