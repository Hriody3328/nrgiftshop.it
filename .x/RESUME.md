# Resume
_Last updated: 2026-12-09_

## Current goal
Build NR Gift Shop: dynamic Django shop (IT/EN, PayPal, offers, coupons, reviews, returns) + mobile-first staff portal (orders, payment ledger, FIFO stock, profit reports), matching web-demo-templates/.

## Where it stopped
- Project made self-contained (root CLAUDE.md, .claude/skills+agents, memory in .x/.memory, git init on main; first commit done 2026-12-09 at the user's request; remote origin = https://github.com/Hriody3328/nrgiftshop.it (private), main pushed).
- plan-005 v2 and plan-006 v2.1 written and adversarially reviewed. Owner confirmed P1–P4 (keep deposit on refused delivery, C expires after 48h, counter sale in plan-008, cancel request plan-007/008).
BRD v0.1 (docs/BRD/00–12) approved. Decisions 0001–0005 accepted. docs/ROADMAP.md v1.0 has 15 plans in 6 milestones. No code yet, no git repo yet.

- Interview round 2 done (BRD 00 §6.1 Q17–Q33): commit only after all plans; GitHub private repo (URL pending); EU VPS+Docker; Gmail SMTP; Sendcloud; PayPal+COD only, no COD fee; IVA-in-cost setting (accountant to confirm); **variants (D0007)**; flat ship fee; own staff deliver; domain nrgiftshop.it; seed demo data; PDF receipt; **Telegram bot for staff alerts**; Umami/Plausible; **AI chat bot at launch (plan-016, read-only, API from owner)**.

- docs/architecture/ added (data-model, data-flow, process-flows) v0.2 after adversarial review; owner decisions D1–D8 in BRD 00 §6.2. Review follow-ups for plan-005 v2.1 / plan-006 v2.2 are in data-model.md §13 and .x/.task/tasks.md.

## Next steps
**DOCS ONLY — do not build or write code until the user explicitly says so.**
1. Write the remaining plan docs with /plan-new in ROADMAP v1.1 order: 001, 002, 003, 004, then plan-005 v2.1 (variant revision), 007–014, 016, 015. plan-006 is done (v2.1).
2. Do NOT commit until all plans are written (Q17).
3. When all docs are done, wait for the user's go-ahead to build.

## Open questions for the user
- AI provider API for plan-016.
- Q23 VAT regime (accountant).
- Q8 real company data (P.IVA, address, PayPal Business, Google OAuth): needed only for plan-015 go-live.

## How to verify
Docs only so far. Read docs/ROADMAP.md and docs/BRD/README.md.
