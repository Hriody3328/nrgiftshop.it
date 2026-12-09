# Tasks

## Now
- [x] /plan-new 001 Project setup (draft v1)

## Next
- [ ] plan-001 (v1.2, build order WP0 → WP3 → rest) WP0 Skeleton · WP1 Tooling · WP2 Docker · WP3 Accounts · WP4 i18n · WP5 Storefront layout · WP6 Portal shell · WP7 Audit · WP8 Notify + integrations · WP9 Core job + health · WP10 CI + tests (T01–T34)
- [x] plan-001 owner decisions P1–P6 answered (Django 6.1→6.2 LTS, Google Drive backup, Sentry EU, UptimeRobot, anonymise, customer 7 days)
- [ ] plan-001 final approval from owner
- [ ] plan-007: GDPR delete = anonymise (P5); customer session 7 days (P6)
- [ ] plan-015: UptimeRobot on /healthz (P4); Google Drive backup account + rclone token; monthly restore test
- [ ] plan-001: confirm Django 6 CSP setting names and allauth trusted-proxy / rate-limit settings with context7 at build time
- [ ] plan-005 v2.1: shop_tick/JobRun now live in core (plan-001); plan-005 only registers expiry
- [ ] plan-002 Catalogue
- [ ] plan-003 Storefront
- [ ] plan-004 Stock & purchases
- [ ] plan-005 v2.1 revision: product → variant (D0007), flat ship fee, no COD fee, PDF receipt + all items in docs/architecture/data-model.md §13 (channel/counter sale row, closing credit, expire/reject guard, record_manual_refund, Cancelling→New, return rows, related_payment, total>0, OrderLineCost, pay token, cancel request fields)
- [ ] plan-005 v2.1 also: D1 (B/C only Express or Pickup), D2 (staff cancel unpaid only), D4 (release on refused), D6 counter sale, D7 owner override to C
- [ ] plan-006 v2.2: related_capture → related_payment; register reconcile in core tick registry with max_age 30 min (watchdog per task, plan-001 v1.1); move PayPal client from payments/paypal/ to integrations/paypal/ (D0008); per-view CSP override for the PayPal SDK
- [ ] plan-007 … plan-015 + plan-016 AI chat bot (see docs/ROADMAP.md)
- [ ] Owner: AI provider API for plan-016
- [x] First git commit (user asked 2026-12-09; overrides Q17)
- [ ] plan-006 WP1 PayPal client
- [ ] plan-006 WP2 Models & migrations
- [ ] plan-006 WP3 Services: verification gate
- [ ] plan-006 WP4 API
- [ ] plan-006 WP5 Storefront UI (delete simulated paypalFlow)
- [ ] plan-006 WP6 Portal refunds & review
- [ ] plan-006 WP7 Reconcile job & alerts
- [ ] plan-006 WP8 Security test suite T01–T36

## Done
- [x] Analyse demo templates
- [x] /x-init workspace
- [x] BRD 00–12 written and approved (2026-12-09)
- [x] Decisions 0001–0005 accepted
- [x] ROADMAP v1.0 (15 plans, 6 milestones)
- [x] Interview round 2: Q17–Q33 (BRD 00 §6.1), D0007 variants, BRD 13 AI chat, ROADMAP v1.1 (16 plans)
