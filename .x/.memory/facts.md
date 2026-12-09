# Project facts

Conventions, gotchas and decisions learned while working. One bullet each, newest first.

- 2026-12-09: Git remote `origin` = https://github.com/Hriody3328/nrgiftshop.it, branch `main` tracks origin/main. The user allowed pushing to this repo; still commit only when asked.

- 2026-12-09: Interview round 2 decisions live in docs/BRD/00-overview.md §6.1 (Q17–Q33). Key: variants per D0007 (stock/lots/reservations on Variant), Telegram for staff alerts (not Instagram: IG API only messages users within 24h), AI chat bot read-only at launch (plan-016), no commit until all plans written.
- 2026-12-09: Project is self-contained. Root CLAUDE.md holds the rules; memory lives in .x/.memory (global auto memory disabled via .claude/settings.json `autoMemoryEnabled: false`); scratch in .x/.tmp; local artifacts in .x/.artifacts.
- 2026-12-09: Skills/agents copied into .claude/. Claude Code docs: a personal (~/.claude) skill with the same name WINS over the project skill, while project agents win over user agents. The project x-init differs (does not ignore .x/) — x-init is already done; never re-run the global one here.
- 2026-12-09: .x/ is tracked in git (only .x/.tmp/ ignored) so another PC resumes from the repo.
- Design source of truth: web-demo-templates/ (v4). Reuse its CSS as-is; tokens in assets/css/style.css :root.
- Hard rule: order cannot be Delivered with balance > 0 (BRD 02 §2).
