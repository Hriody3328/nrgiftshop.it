# Project facts

Conventions, gotchas and decisions learned while working. One bullet each, newest first.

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
