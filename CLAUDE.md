# NR Gift Shop — project rules for Claude

These rules make this repo self-contained: any PC with Claude Code can clone it and continue from where the last session stopped. They override any global or default behaviour.

## 1. Everything stays inside this project folder
| What | Where | Never |
|---|---|---|
| Memory (facts, feedback, decisions learned) | `.x/.memory/` (index: `.x/.memory/MEMORY.md`, one file per memory) | the global `~/.claude/projects/.../memory/` folder |
| Working state | `.x/RESUME.md`, `.x/.status/`, `.x/.task/` | anywhere else |
| Scratch, temp output, downloads | `.x/.tmp/` (git-ignored) | the system scratchpad, `/tmp`, `%TEMP%` |
| Pages, HTML previews, diagrams, reports | `.x/.artifacts/` or `docs/` as local files | claude.ai artifacts, Claude Docs, NotebookLM or any publish / upload tool |
| Skills and agents | `.claude/skills/`, `.claude/agents/` (copied into the repo) | relying on one PC's global setup |
| Requirements, plans, decisions, architecture | `docs/BRD/`, `docs/plan-<id>/`, `docs/decisions/`, `docs/architecture/`, `docs/ROADMAP.md` | — |
| Ideas not asked for | `.x/.ai-suggest-me/` | inside the code |

Before writing any file, check that the path is under this project root. Reading outside is fine. Writing outside is not, unless the user asks for it explicitly.

## 2. Start of every session
1. Read `.x/RESUME.md`, `.x/.status/status.md`, `.x/.task/tasks.md`, `.x/.memory/MEMORY.md` (+ the memory files it lists), `docs/ROADMAP.md`.
2. Run `git status` and `git log --oneline -5`. If the code and the notes disagree, trust the code and say so.
3. Or simply run `/resume`. Save state with `/checkpoint` before stopping or `/clear`.
4. Do not rely on chat history from another PC. If a fact is not in the repo, it is not known: ask the user instead of guessing.

## 3. Current phase: BUILD plan by plan
- 2026-12-09: the project lead said to build **plan-001 (Project setup)**. Build only plans the user has approved for building; every other plan stays documentation until the user says so.
- Plans still to write follow ROADMAP order (v1.1, 16 plans). plan-005 needs v2.1 (variants, D0007), plan-006 needs v2.2.
- Commit or push only when the user asks (BRD 00 Q17 is superseded: the user asked for commits).
- Local dev without Docker on this PC: PostgreSQL 17 on localhost, role `nrgift`, db `nrgift_dev` (credentials only in `.env`, never read or print it).

## 4. Language
- Reply to the user in **Bangla (Bengali script)**, even when they write in romanized Bangla or English. Keep code, commands, paths and technical terms in English.
- Docs, code comments and commit messages are in English unless the user asks otherwise.

## 5. How work is done (tiers)
- **Tier 0:** questions, small doc fixes → do it directly.
- **Tier 1:** 1–3 files with a clear spec → do it, then run the checks.
- **Tier 2:** features and multi-file work → `/orchestrate`: scout → architect → implementer → test-engineer → ui-verifier (frontend) → reviewer + security-auditor → fix (max 2 rounds) → `/checkpoint`.
- Agents do not see the chat. Give them the goal, paths, constraints and the expected output. Treat their reports as claims and check anything important.
- Never say something is done or tested unless a check really ran and passed.
- Ask before destructive or outward-facing actions: deleting data, force push, deploy, publishing, migrations on shared DBs.

## 6. Money and security (top priority)
- No path may confirm an order or record PayPal money without a verified PayPal capture: [D0006](docs/decisions/0006-paypal-verification-gate.md), [plan-006](docs/plan-006/plan.md), [plan-005](docs/plan-005/plan.md).
- Every plan that touches orders, payments, refunds, coupons, stock or delivery gets an **independent adversarial review** (architect agent) before it is called final.

## 6a. Code quality and mobile (mandatory)
- **SOLID, the Django way** ([D0008](docs/decisions/0008-solid-coding-principles.md)): thin views; forms / serializers validate; **services** own business rules and transactions; **selectors** for reads; models hold data + DB constraints; outside services behind `integrations/*` adapters with a `Protocol`; one-way app dependencies, lower layers talk up only through hooks. No business logic in views, templates, admin or `save()`.
- **No browser reload on navigation** ([D0011](docs/decisions/0011-spa-navigation.md)): every menu, link and form inside the portal changes the page in place (the storefront keeps normal page loads, owner 2026-12-20) (htmx `hx-boost` on `<body>`, thin progress bar from `static/shared/nav.js`). New pages must work both after a boosted click and on a direct load; page JS is loaded by the base and initialises on `htmx:load` (never a `<script>` in a page block); containers with `hx-target`/`hx-select`/`hx-swap` that hold links get `hx-disinherit`; downloads, logout, language switch, auth, checkout and payment get `hx-boost="false"`. The e2e check for a new page clicks into it and asserts no reload (`window.__spa`). Scripts and stylesheets only through `{% static %}` (their URL carries `?v=<digest>`; Caddy caches /static/ as immutable).
- **Mobile first everywhere** ([D0009](docs/decisions/0009-mobile-first.md)): build for 360 px first. UI work is done only when `ui-verifier` has checked 360 / 390 / 768 / 1280 px (no horizontal scroll, tap targets ≥ 44 px, no console errors) and Lighthouse mobile meets the thresholds.
- Every plan names its service / selector / adapter files and lists the phone layout of each page.

## 7. Stack and docs lookup
- Django + PostgreSQL, server-rendered templates + HTMX, DRF only where JS needs JSON ([D0001](docs/decisions/0001-stack-django-templates-htmx.md)). Load `.claude/skills/stack-django-drf` before writing or reviewing Django code.
- Look up library APIs (Django, DRF, allauth, PayPal…) with context7 instead of guessing. Say so when something could not be checked.

## 8. Git
- Default branch `main`. Commit or push only when the user asks. Never commit `.env` or secrets.
- `.x/` **is tracked** (it carries the state between PCs). Only `.x/.tmp/` is ignored.
- Commit messages end with: `Co-Authored-By: Claude <noreply@anthropic.com>`
