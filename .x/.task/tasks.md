# Tasks

## Now
- [x] /plan-new 001 Project setup (draft v1)

## Next
- [x] plan-006 v2.3 written + adversarially reviewed (2026-12-15)
- [x] plan-006 built WP1-WP9, reviewer + security-auditor x2, fix rounds 1-2, ui checks (e2e 50, portal 24/24), Lighthouse (2026-12-16)
- [ ] plan-006: commit + push when the user asks (all uncommitted, many files; never `docs/user pass.txt`)
- [ ] Owner: add PAYPAL_MODE, PAYPAL_CLIENT_ID, PAYPAL_CLIENT_SECRET, PAYPAL_MERCHANT_ID, PAYPAL_WEBHOOK_ID and PICKUP_PIN_KEY (empty) to .env.example (the only failing unit test)
- [ ] Owner (later): PayPal sandbox app keys in .env, then the manual run `.x/.test/plan-006-sandbox.md` (runbook docs/ops/paypal.md §3-5, cloudflared tunnel for webhooks)
- [ ] Owner: confirm Italian wording (Acconto vs caparra, "Togli" for Clear, "Storno", tu-form in the portal)
- [ ] BRD 02 §7 still mentions a "PDF receipt" (plan-006 decided no PDF): align the BRD
- [ ] plan-006 follow-ups: .x/.ai-suggest-me/plan-006-followups.md (webhook verify cap / local signature check, session_hash, fake fee/net, Lighthouse footer h5 + chip contrast)
- [ ] plan-011 Coupons: owner answers Q1–Q7 (docs/plan-011/plan.md), then build C1 orders seams → C2 marketing app → C3 storefront ∥ C4 portal → C5 i18n/mobile/docs
- [x] plan-005 Build A built + reviewed + committed (2026-12-14)
- [ ] Owner: add `PICKUP_PIN_KEY=` to .env.example (Claude is denied)
- [ ] plan-003 Storefront, then plan-005 Build B
  - [x] plan-005 Build B built (B1-B4), reviewed, 2 fix rounds, ui-verified (2026-12-15), not committed
  - [x] plan-005 Build B follow-ups: Lighthouse (pass), resend timing, portal settle, draft terms page, plan-006 hand-off, portal scroll-up stall fixed
  - [ ] plan-005 Build B: commit when the user asks; owner approves terms + privacy text
  - [x] Owner approved plan-003 with all 17 defaults (2026-12-14)
  - [x] plan-003 WP0 shell, URLs, i18n · WP1 public selectors + seed_demo_stock · WP6 shop social fields (parallel)
  - [x] plan-003 WP2 shop + search · WP3 product · WP4 home/about/wishlist/privacy · WP5 contact (parallel)
  - [x] plan-003 WP7 e2e, IT translations, docs; reviewer + security-auditor + ui-verifier; fix round 1
  - [ ] plan-003: Lighthouse mobile on /it/, /it/negozio/, a product page (not run yet)
  - [x] plan-003: committed and pushed (3b5cefa)
  - [ ] Owner: approve privacy placeholder text and Italian wording
  - [ ] plan-003 follow-ups: .x/.ai-suggest-me/plan-003-followups.md
- [ ] plan-010 hand-off: `apps/storefront/selectors/offer.py` `hero_offer()` returns None (demo only with DEBUG + STOREFRONT_DEMO_OFFER in dev.py). plan-010 makes it return the active offer (title, ends_at, first 3 offer-line cards) and links the card to the offer filter; the hero card, countdown.js and CSS are ready.
- [ ] plan-005: T08 provider-race test with plan-010; decide free shipping for Express; `uv lock` for hypothesis
- [x] plan-017 approved + adversarial review done; Build A (money screens) built and verified, not committed
- [x] plan-017 Build B built and verified (Users screens, identity hardening), not committed
- [ ] plan-017: Lighthouse mobile on Payments (gate Perf>=85, A11y>=90); security Low notes: reset-page timing oracle (A16), Shop info has no re-auth/alert
- [ ] plan-017 WPs: WP1 shop domain, WP2 accounts actors + owner user actions, WP3 settings screens, WP4 users screen, WP5 e2e + IT translations, WP6 docs (plan-005 F13/WP1, data-model, ROADMAP row)
- [x] plan-001 built (v1.3): WP0–WP10, review fixes applied, local checks green
- [ ] plan-001: verify Docker build/compose/Caddy/backup-restore and GitHub Actions on first push
- [ ] plan-001: run makemessages/compilemessages on a PC with gettext
- [x] plan-001 owner decisions P1–P6 answered (Django 6.1→6.2 LTS, Google Drive backup, Sentry EU, UptimeRobot, anonymise, customer 7 days)
- [ ] plan-007: GDPR delete = anonymise (P5); customer session 7 days (P6)
- [ ] plan-015: UptimeRobot on /healthz (P4); Google Drive backup account + rclone token; monthly restore test
- [ ] plan-001: confirm Django 6 CSP setting names and allauth trusted-proxy / rate-limit settings with context7 at build time
- [ ] plan-005 v2.1: shop_tick/JobRun now live in core (plan-001); plan-005 only registers expiry
- [x] plan-002 Catalogue: plan written (docs/plan-002/plan.md v1)
- [x] plan-002 built (WP0–WP7), reviewer + security-auditor fixes done (1 round)
- [ ] plan-002: commit when the user asks; first CI run verifies Lighthouse (3 runs), Caddyfile, workflows
- [ ] plan-002: no separate independent architect review of price rights/delete rules was run (reviewer + security-auditor only)
- [ ] plan-002: run makemessages/compilemessages on a PC with gettext (po/mo made with polib)
- [ ] plan-002 follow-ups: see .x/.ai-suggest-me/plan-002-followups.md
- [x] plan-003 note: demo card buttons below 44 px (hearts 44x44 now; .pc-add comes with plan-005)
- [ ] plan-004 Stock & purchases
- [ ] plan-005 v2.1 revision: product → variant (D0007), flat ship fee, no COD fee, PDF receipt + all items in docs/architecture/data-model.md §13 (channel/counter sale row, closing credit, expire/reject guard, record_manual_refund, Cancelling→New, return rows, related_payment, total>0, OrderLineCost, pay token, cancel request fields)
- [ ] plan-005 v2.1 also: D1 (B/C only Express or Pickup), D2 (staff cancel unpaid only), D4 (release on refused), D6 counter sale, D7 owner override to C
- [ ] plan-007 … plan-015 + plan-016 AI chat bot (see docs/ROADMAP.md)
- [ ] Owner: AI provider API for plan-016
- [x] First git commit (user asked 2026-12-09; overrides Q17)
- [x] plan-006 WP1-WP9 (adapter, models, gate, API, storefront, portal, reconcile/sweep/alerts, security tests, docs + e2e)
- [ ] VPS (Contabo 173.249.14.4) is hardened (.x/.memory/vps.md); Docker + deploy come with plan-015

- [x] Full e2e after the 2026-12-11 UI changes: 71 passed
- [x] reviewer + security-auditor on sidebar v2 and product edit page v3 (2026-12-11, fixes applied)
- [x] Independent architect review of plan-002 price/delete rules (2026-12-11); owner questions in .ai-suggest-me/plan-002-review-2026-12-11.md
- [x] flaky `test_bulk_activate_reports_skipped_with_reason` fixed (language leak)
- [x] Restyle the delete confirm pages

## Done
- [x] Analyse demo templates
- [x] /x-init workspace
- [x] BRD 00–12 written and approved (2026-12-09)
- [x] Decisions 0001–0005 accepted
- [x] ROADMAP v1.0 (15 plans, 6 milestones)
- [x] Interview round 2: Q17–Q33 (BRD 00 §6.1), D0007 variants, BRD 13 AI chat, ROADMAP v1.1 (16 plans)
