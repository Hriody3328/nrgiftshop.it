# Resume
_Last updated: 2026-12-10 (portal shell redesign committed and pushed)_

## Current goal
Build NR Gift Shop: dynamic Django shop (IT/EN, PayPal, offers, coupons, reviews, returns) + mobile-first staff portal (orders, payment ledger, FIFO stock, profit reports), matching web-demo-templates/.

## Where it stopped
- Project made self-contained (root CLAUDE.md, .claude/skills+agents, memory in .x/.memory, git init on main; first commit done 2026-12-09 at the user's request; remote origin = https://github.com/Hriody3328/nrgiftshop.it (private), main pushed).
- plan-005 v2 and plan-006 v2.1 written and adversarially reviewed. Owner confirmed P1–P4 (keep deposit on refused delivery, C expires after 48h, counter sale in plan-008, cancel request plan-007/008).
BRD v0.1 (docs/BRD/00–12) approved. Decisions 0001–0005 accepted. docs/ROADMAP.md v1.0 has 15 plans in 6 milestones. No code yet, no git repo yet.

- Interview round 2 done (BRD 00 §6.1 Q17–Q33): commit only after all plans; GitHub private repo (URL pending); EU VPS+Docker; Gmail SMTP; Sendcloud; PayPal+COD only, no COD fee; IVA-in-cost setting (accountant to confirm); **variants (D0007)**; flat ship fee; own staff deliver; domain nrgiftshop.it; seed demo data; PDF receipt; **Telegram bot for staff alerts**; Umami/Plausible; **AI chat bot at launch (plan-016, read-only, API from owner)**.

- docs/architecture/ added (data-model, data-flow, process-flows) v0.2 after adversarial review; owner decisions D1–D8 in BRD 00 §6.2. Review follow-ups for plan-005 v2.1 / plan-006 v2.2 are in data-model.md §13 and .x/.task/tasks.md.

## plan-001 build (2026-12-09)
- User said "project setup ta kore felo": plan-001 v1.3 BUILT (not yet committed). Django 6.1.4, allauth 65.23.1, psycopg 3.3, Python 3.13, uv.
- Local dev without Docker: PostgreSQL 17 on localhost, role `nrgift` (CREATEDB), db `nrgift_dev`, extensions btree_gist + pg_trgm in nrgift_dev and template1. `.env` written (never read it). `.env.example` is blocked by a deny rule; Docker/backup keys live in docker/prod.env.example.
- Verified by me: check, makemigrations --check, ruff, mypy, lint-imports, pytest 147 passed + 16 e2e skipped; Playwright mobile e2e 16/16 at 360/390/768/1280 (owner e2e-owner@example.it, password in .x/.tmp/e2e_pw.txt); Lighthouse mobile /it/ perf 0.98 a11y 0.94, login 0.96 / 1.0; /healthz 200 after shop_tick, /healthz/live 200.
- Review: reviewer + security-auditor; 12 confirmed findings fixed in one round (health deadlock, SMTP timeout, admin loop, fallback address, prod required keys, atomic fallback, poll savepoints, create_owner validation, create_superuser, log redaction, /portal/telegram/ page, infra hardening).
- NOT verified (no Docker on this PC, nothing pushed): Docker image build, compose, Caddy validate, backup/restore (T34), GitHub Actions. gettext missing: .po/.mo made with polib — run makemessages/compilemessages on a PC with gettext.

## plan-002 Catalogue (2026-12-09)
- Plan approved by the user and BUILT (uncommitted): apps/catalogue (models, services, selectors, hooks, seed), apps/portal/catalogue (views, forms, tables), apps/core imaging + csv_export + shop_format, integrations/imagefetch, portal Products (Table/Site view) and Categories screens, shared card partial + cards.css, Italian translations.
- Verified by me: manage.py check, makemigrations --check, ruff, mypy, lint-imports, pytest 673 passed + 38 e2e skipped; Chrome e2e (tests/e2e/test_catalogue_layout.py, `--browser-channel chrome`) 21 passed. Reviewer + security-auditor findings fixed (1 round).
- Local dev runs on this PC: .venv, PostgreSQL role nrgift / db nrgift_dev, `.env` rewritten (never read it), runserver on :8000, seed_demo_catalogue --images=placeholder loaded 52 products.
- NOT verified: Lighthouse (0.83 once on the DEBUG server), Caddyfile, GitHub workflows, `--images=download`, makemessages (gettext missing).
- User preference: ask as little as possible (.x/.memory/feedback-fewer-questions.md).

## Portal shell (2026-12-10)
- Own full-height sidebar (no top bar on >=1024px), profile popover (language, theme, account), dark mode (`nr-theme`), dense desktop sizes for mouse devices only (D0009 amended), products toolbar in one row.
- Sidebar v2: collapsible groups (icon, label, count, caret), icon before every item, hide to an icon rail with hover flyouts, group open state + scroll kept in sessionStorage (`nr-side-groups`, `nr-side-scroll`), rail state in localStorage (`nr-side`). Files: templates/portal/partials/sidebar.html, static/portal/{sidebar,theme,portal}.js/css, apps/portal/menu.py.
- Verified: e2e `-m mobile --browser-channel chrome` 60 passed, apps/portal 432 passed, ruff clean. NOT reviewed by reviewer/security-auditor after the sidebar v2 work.
- Other PC: needs PostgreSQL + `.env` (never committed), `uv sync`, `manage.py migrate`, `seed_demo_catalogue --images=placeholder`. e2e needs a throwaway DB (nrgift_e2e) + `create_owner` e2e-owner@example.it.

## Next steps
0. Check the first GitHub Actions run (Docker/Caddy/Lighthouse) after the push.
1. Next plan: plan-003 Storefront (needs the user's go to build).
2. Write remaining plan docs in ROADMAP v1.1 order: 002, 003, 004, plan-005 v2.1, plan-006 v2.2, 007–014, 016, 015. Build each only when the user says so.

## Open questions for the user
- AI provider API for plan-016.
- Q23 VAT regime (accountant).
- Q8 real company data (P.IVA, address, PayPal Business, Google OAuth): needed only for plan-015 go-live.

## How to verify
Docs only so far. Read docs/ROADMAP.md and docs/BRD/README.md.
