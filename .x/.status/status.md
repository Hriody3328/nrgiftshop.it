# Status

| Plan | State | Updated | Note |
|---|---|---|---|
| BRD + ROADMAP | approved | 2026-12-09 | ROADMAP v1.1; interview Q17–Q33 recorded; Q8 open (go-live only) |
| Architecture (data model, data flow, process flows) | v0.2 | 2026-12-09 | adversarial review done, fixes applied; owner decisions D1–D8 recorded (BRD 00 §6.2) |
| plan-001 Project setup | built, pushed (946bf83) | 2026-12-09 | v1.3; all local checks green; Docker/CI/backup unverified (no Docker here) |
| plan-005 Cart, checkout & orders | planned | 2026-12-09 | final v2; **v2.1 revision needed: product → variant (D0007)** |
| plan-006 PayPal integration | planned | 2026-12-09 | v2.1 (aligned with plan-005 v2); build after plan-005 |
| plan-002 Catalogue | built, pushed (19e01b3) | 2026-12-10 | WP0–WP7 built; review + security fixes applied; 673 pytest passed; Chrome e2e 21/21; Lighthouse and Caddy/CI unverified |
| Portal shell redesign + sidebar v2 | built, pushed (889c6dc, a5207f5) | 2026-12-10 | not yet reviewed by reviewer / security-auditor |
| Portal products/categories UI (2026-12-10..11) | built, committed | 2026-12-11 | list v5, phone scroll window, edit page Page/Form layouts, category screens; e2e 71 passed on 2026-12-11; not reviewed by reviewer / security-auditor |
| plan-017 Portal settings forms | Build A + Build B built (uncommitted) | 2026-12-11 | Shop info / Shipping / Payments / History + Users screens; independent plan review, reviewer + security-auditor per build, findings fixed; 1127 unit tests, 115 e2e (mobile) passed. Open: Lighthouse, commit, owner questions 1-11 (defaults adopted), security notes (reset-page timing, Shop info no re-auth), owner-email workaround via demote |
| plan-004 Stock & purchases | Build A + B committed (eee2bdd, 0eb0bb7) | 2026-12-12 | docs/plan-004/plan.md, 641 lines. Build A = stock core, suppliers, purchases, stock screens; Build B = adjustments, damaged, rate panel, alerts. 10 owner questions with defaults. Owner decisions 2026-12-12: low-stock digest to everyone (owner + staff); other defaults ok. Also: no deposit auto-confirm (shop.0003), only full PayPal payment auto-confirms | Build A: stock core + suppliers + purchases + stock screens; plan review v2, reviewer + security-auditor, fix round 1 done; 1506 unit, 171 e2e passed. Open: Lighthouse, Build B (adjustments, damaged, rate panel, alerts). Build B: adjustments, damaged, rate panel + suggested price, rate-jump, low-stock digest (owner+staff), stock-check job; reviewer + security-auditor + fix round done; 1764 unit, 221 e2e (2 login flakes passed on rerun). Lighthouse mobile all new pages perf>=95 a11y=100. Open: owner Qs, plan-005 next.
