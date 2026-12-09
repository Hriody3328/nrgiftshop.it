# Resume
_Last updated: 2026-12-09 (plan-001 built)_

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

## Next steps
1. Ask the user to commit + push plan-001 code; first GitHub Actions run will verify Docker/CI parts.
2. Write remaining plan docs in ROADMAP v1.1 order: 002, 003, 004, plan-005 v2.1, plan-006 v2.2, 007–014, 016, 015. Build each only when the user says so.

## Open questions for the user
- AI provider API for plan-016.
- Q23 VAT regime (accountant).
- Q8 real company data (P.IVA, address, PayPal Business, Google OAuth): needed only for plan-015 go-live.

## How to verify
Docs only so far. Read docs/ROADMAP.md and docs/BRD/README.md.
