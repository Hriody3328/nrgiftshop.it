# Tasks

## Now
- [x] /plan-new 001 Project setup (draft v1)

## Next
- [x] 2027-01-01 home PC: money pages, storefront audit + fixes, plan-012 slice B (customer return request). Committed + pushed.
- [ ] Add `return_request_seed.py` + `variant_seed.py` to nightly.yml so those e2e tests stop skipping
- [x] 2026-12-31 home PC: customer Returns pages redesign (few entries, every screen). Committed + pushed.
- [x] 2026-12-31 home PC: storefront SEO, cookie box removed, legal drafts IT + EN, plan-015 C5 copy commands + runbook. Committed + pushed (`a1d81e5`).
- [ ] Owner: check the new gold; choose the products for the copy; release date
- [ ] Before stage 2 (online orders): withdrawal button, standard shipping in a withdrawal refund (adviser first)
- [x] 2026-12-30 office PC: plan-015 C2 CI green (`cfeffeb` `6e220fd` `3eb2719` `fb91390`), C4 .env.example key names, C6 robots.txt + noindex (`5007cc8`), C1 menu hides unbuilt pages (`7410ca7`), nightly e2e settings tracked + fixes (`39c03f3` `d9b4b94` `bfe427f`). Committed + pushed.
- [ ] Check the nightly run 52746217687 (`gh run view`); fix if red
- [ ] Flaky e2e `test_supplier_pay_ui.py::test_back_arrow_goes_to_the_page_it_came_from[1280]`: read the errors the assertion now prints in the next nightly
- [ ] **plan-015 C5: run the copy** from the office PC (commands built 2026-12-31, docs/ops/deploy.md); ask the owner before deleting TEST product 200
- [ ] Thu 31 18:00 go/no-go (plan-015 §5)
- [x] 2026-12-30 home PC: offer pages redesign (detail, New, Edit, Duplicate, list); only the password in the dialog (`password_first(resume=...)`). Committed + pushed.
- [ ] Owner: name the next page to redesign
- [x] 2026-12-29 office PC: Settings/Users redesign + Help guide EN/BN/IT (`fe8eb79`); counter sale on one page (photos, folded customer, extras / PayPal QR / Sale done dialogs) + 80 mm till ticket + order pill tap target (`cbdc900`). Committed + pushed.
- [ ] Owner: print a ticket on the real POS printer (PC USB and phone Bluetooth); adjust if needed
- [ ] Owner: find out whether the shop has an RT (registratore telematico); ticket wording may change
- [ ] Offers waiting for the owner: variant stock pill in the product editor; counter search grouped by product; Help guide for Shop info + Users; read-only roles page
- [x] Product editor redesign + options/variants in dialogs + portal English names by default (2026-12-28 office PC, committed + pushed; RESUME first section)
- [ ] Delete TEST product 200 "TEST Tazza (prova varianti)" from the office dev DB before the release data copy
- [ ] Owner to decide: `docs/user pass.txt` (untracked) -> move out of the repo or add to .gitignore
- [ ] Maybe: copy the default variant's weight when generating variants (ask the owner)
- [ ] **plan-015 Go-live, release 1 on Fri 2027-01-01** (docs/plan-015/plan.md v1.1, Review 1 written in): owner answers §9 (domain/DNS, company data, legal texts, opening stock, email, backup OAuth) -> Tue 29 C2/C4-C6 + DNS + holding page -> Wed 30 full tests, code freeze 18:00 -> Thu 31 fresh DB + data copy + go/no-go 18:00. Stage 2 (checkout) after the PayPal proofs. plan-026 after the release (owner to confirm), then plan-027.
- [x] Portal design pass 2026-12-27 (office PC): purchase/return detail split, report modal (slim icons + Share PDF), supplier Ledger in modal, adjustments rows, stock card redesign + transaction numbers, adjust/damaged forms. Committed + pushed.
- [ ] After the design pass: (e2e reports / stock fixed in G-pre 2026-12-28); Italian for the new strings (Share PDF, Tap again to share, Download PDF/Excel, Sale, Details, mode hints); test Share PDF on a real phone after a VPS deploy (needs https).
- [ ] **plan-026 Visitor analytics** (docs/plan-026/plan.md v1.1, Review 1 written in, 2026-12-27): final v1.2 (owner: own system, no cookie banner, defaults) -> build WP0..WP8 when the owner says. Adviser check of texts + LIA before go-live.
- [ ] **plan-027 Dynamic roles** (docs/plan-027/plan.md **v1.5, G-pre done 2026-12-28, gates.md; next: owner's word -> §14 items 4-6 -> branch plan-027 -> Phase 0**; v1.4: §1a non-regression contract = G-pre plan check, full gate G0-G7 after every package incl. e2e + manual smoke, stop rule, gates.md log, two-step rehearsed deploy; adversarial build-ready, security buildable; defaults approved): build only when the owner says. Before Phase 0 (the reconcile fix is committed, `405589e`): office PC pushes and stops editing `apps/portal/**` + `templates/portal/**`, freeze on a clean commit. Then Phase 0 harness (`PARITY=1`, own TEST_DB_NAME) -> WP1 -> WP2..WP5 one after another (harness after each) -> WP6 -> Phase 2 UI -> adversarial re-review after Phase 1 and Phase 2. Not with plan-026 at the same time.
- [ ] **plan-028 Portal / storefront hosts** (docs/plan-028/plan.md, D0016, 2026-12-28): plan v1.1 only (adversarial review written in). Next: the owner's answers to the 9 decisions. Build after plan-027, switch on with plan-015, only when the owner says.
- [x] **plan-029 Stock ledger + price changes** (docs/plan-029/plan.md, 2026-12-28): A to D BUILT. Left: refresh the plan-027 baselines before plan-027 starts.
  - [ ] WP1 Host core and guard: `apps/core/hosts.py`, `host_paths.py`, `apps/accounts/host_middleware.py`, settings (`PORTAL_URL`), env examples
  - [ ] WP2 Auth split: login and reset by account kind, layouts, language, 404 page (parallel with WP3)
  - [ ] WP3 Links and landing: `pay_url` to the shop host, mail / alert links, "View site", `apps/portal/landing.py` (parallel with WP2)
  - [ ] WP4 Server files, CI, docs: Caddy, compose, `docs/ops/domains.md`, webhook and Google notes, plan-026 note
  - [ ] WP5 Proof: route matrix, cookie isolation, mail links, two-host e2e; reviewer + security-auditor + adversarial architect + ui-verifier
  - [ ] WP6 Go-live switch with plan-015 (owner's word): DNS, certificates, `.env`, webhooks, old IP redirects
  - [ ] WP7 After two stable weeks: `PORTAL_URL` required in production
  - [ ] Later: L1 portal IP list + L2 trusted devices (together), L3 storefront request guard; optional L4 drop `/portal/`, L5 two processes
- [x] **plan-009 slice A Home & banners** BUILT 2026-12-26, committed 2026-12-26 (not pushed) (docs/plan-009/plan.md v1.1 + Build notes): WP-A content core -> WP-B storefront || WP-C portal
- [x] **plan-009 slice B Pages** BUILT 2026-12-27, committed + pushed 2026-12-27 (docs/plan-009/pages.md v1.1 + Build notes): WP-A content core -> WP-B storefront || WP-L legal codes || WP-C portal -> reviews -> WP-D e2e -> 2 fix rounds
- [ ] plan-009 slice B: owner checks /portal/pages/ (and banners) and publishes the pages (cookie, returns, shipping, FAQ, corporate are 404 until published)
- [x] VPS deploy 2026-12-27: `e40840f` with the dev DB + media copy (no old-DB backup, owner's choice)
- [ ] CI is red since 2026-12-24 on config only (dummy env lacks PICKUP_PIN_KEY / IP_HASH_SALT / OWNER_ALERT_EMAIL / SITE_URL; no app.caddy for the Caddyfile check), so CI tests never run: see .x/.ai-suggest-me/2026-12-27-ci-red-config.md (fix when the owner says)
  -> WP-D e2e + docs; reviewer + security-auditor; UI check 360/390/768/1280. Slice B (Pages) later.
- [ ] **plan-024 PayPal QR at the counter**: built 2026-12-26, committed + pushed 2026-12-27. Left: real sandbox test (one paid, one cancel, one expiry, one refund; list in .x/.test/plan-006-sandbox.md), native check of the new Italian texts
  → WP2 payments + phone page ∥ WP3 portal → WP4 e2e, locale, docs; then an independent review of the code.
- [ ] plan-006 manual sandbox run: paypal_check ok 2026-12-26; needs a sandbox Personal (buyer) login for the first real capture.
- [x] **plan-012 Returns slice A** (docs/plan-012/plan.md, v1.1) BUILT 2026-12-25: A1 data → A2 stock ∥ A3a → A3b → A4 payments
  → A5a pages → A5b refund pages; 3 reviews, fix rounds 1 + 2, UI verified; committed 2026-12-26 (not pushed).
- [ ] plan-012 slice B: customer return request on the storefront (approved defaults).
- [ ] plan-012 slice C: R17 returns report.
- [ ] plan-012 follow-ups: `.x/.ai-suggest-me/2026-12-25-plan-012-followups.md` (late refund mail A-m7, Send again keeps the
  note, stuck settle back-off), `2026-12-25-plan-012-withdrawn-exit.md`.
- [x] **plan-025 Report viewer** BUILT 2026-12-25 (WP1-WP6, Review 2 fixed, Change 1 modal); committed `d54d6dd` (not pushed).
- [ ] Owner: ledger and Tax Free in the modal too? (default: stay as pages)
- [ ] plan-025 follow-ups: `.x/.ai-suggest-me/2026-12-25-plan-025-followups.md`
- [x] **New online orders badge** BUILT 2026-12-25, committed `4236505` (not pushed) (owner 2026-12-24, approved; build after plan-023 lands): red count on the
  Online tab of /portal/orders/ = online orders created since THIS staff user last opened the Online tab.
  Per-staff marker in the DB (small portal model + migration, OneToOne user, `online_seen_at`; first view
  sets it to now, so no backlog count). Count endpoint (staff only) polled with htmx `hx-trigger="every 60s"`
  (no inline JS, CSP), badge hidden at 0; opening the Online tab (?ch=online) sets the marker to now.
  Order read = a selector in apps/orders (count online since t). Tests: unit (count, clear, per-user,
  no access for customers/anon), e2e tab tap + badge, ui-verifier 360/390/768/1280 (tap 44 px).
  Not money/stock: normal reviewer + security-auditor. Menu badge = suggestion only
  (.x/.ai-suggest-me/2026-12-24-new-online-orders-badge-menu.md).
- [x] Orders list: All/Online/Counter moved into the search row (list.html + orders.css, 2026-12-24,
  office PC). Checked: e2e test_orders_ui 6/6, 360/390/768/1280 no scroll / no errors; was:
  tests/e2e/test_orders_ui.py and the 360/390/768/1280 check.
- Owner 2026-12-24: counter payments = manual (cash / card terminal / bank transfer) + PayPal only; no integrated card reader / Satispay for now. plan-024 "PayPal QR at the counter" to be written when the owner says so (reuse plan-006 QR collect + pay token; counter sale must stay unpaid-held until a verified capture, D0006). Owner must create the PayPal Business REST app (sandbox then live): PAYPAL_MODE / CLIENT_ID / CLIENT_SECRET / MERCHANT_ID / WEBHOOK_ID in the VPS .env; webhook https://<domain>/payments/paypal/webhook/ with the 10 events in apps/payments/checks.py.
- plan-022 (docs/plan-022/plan.md): owner answers Q1-Q5 (defaults in bold), then build WP1 data -> WP2 manual confirm + WP4 details backend + WP7 counter contact -> WP3 -> WP6 list, WP5 details pages -> WP8; ui-verifier 360/390/768/1280; e2e serial.
- [x] plan-010 Offers built (OF-B, OF-A, OF-C, OF-D, OF-E), reviews + fixes, UI + Lighthouse checked, dev DB migrated + demo offer (2026-12-23, NOT committed)
- [x] plan-010: committed + pushed 2026-12-24 with the design passes below
- [x] Deploy to the VPS: `b09e412` with the dev DB copy, no old-DB backup (owner), 2026-12-24
- [x] Orders list cards with amounts, order detail + related pages, counter sale redesign (2026-12-24, committed + pushed)
- [ ] Reports redesign: only when the owner asks
- [ ] Storefront `.eyebrow` gold contrast 2.93 (owner picks a darker text gold): `.x/.ai-suggest-me/2026-12-23-eyebrow-contrast.md`
- [x] Commit of the earlier design work: c9126e5 (2026-12-23, pushed 2026-12-24)
- [x] Supplier dropdown on purchase new/edit and return new: searchable, loads 20 at a time from the server, 3-page window (scroll up brings earlier pages back); supplier page and new supplier: one Save only (2026-12-22, uncommitted)
- [x] Coupon list redesign: status cards with counts + Discount given, toolbar search, table from 768 px, phone cards (2026-12-23, uncommitted)
- [x] Product pages design pass: variant, history, bulk price, phone list card, phone edit header (2026-12-23, uncommitted, templates + CSS only)
- [x] Commit / push the supplier dropdown + adjustments item-stock + login + history + coupon list + product pages work (c9126e5, pushed 2026-12-24); deployed 2026-12-24
- [x] plan-020 built: SupplierPayment + credit + overpaid conversion + ledger (stock 0008-0010), Pay supplier / ledger / CSV / picker pages, "Paid now" removed; reviews + 2 fix rounds; unit 6631 passed (1 known .env.example fail); e2e pay 41 + stock (2026-12-22)
- [x] Commit plan-020 (2026-12-22, local only)
- [ ] Push plan-020 when the owner says so
- [ ] Deploy to the VPS when the owner says yes: back up the DB, migrate stock 0006-0010, `convert_overpaid --dry-run`, then for real
- [ ] Owner: staff credit probe decision (.x/.ai-suggest-me/2026-12-22-plan020-staff-credit-probe.md)
- [x] plan-021 Purchase returns: built, reviewed, verified 2026-12-22 (committed the plan-021 commit after 4e4d40d)
- [x] Commit plan-021 + confirm dialog + list lock (the plan-021 commit after 4e4d40d, 2026-12-22)
- [x] Push 4e4d40d + plan-021 and deploy to the VPS with the dev DB copy (2026-12-22)
- [ ] Owner decisions: return credit-total confirm, apply credit to due, staff credit probe (.x/.ai-suggest-me/)
- [x] Supplier pages redesign: list, supplier page, pay, new, refund (2026-12-22 night, committed locally)
- [x] Push the supplier pages redesign (pushed 2026-12-24); deployed 2026-12-24
- [x] Full-width purchase forms + slim top bar; New supplier as a dialog on the list; supplier page view mode with Edit in place; back arrow trail (static/portal/back.js); full width supplier page / pay / ledger (2026-12-22, committed locally after f82b973)
- [x] Push that commit (pushed 2026-12-24); deployed 2026-12-24
- [ ] Owner: other stock forms (returns, adjustments, damaged, refund) full width too?
- [x] Portal SPA navigation (D0011): boost + nav.js + middleware, review fixes, e2e page_change, full unit + e2e + Lighthouse (2026-12-20)
- [x] Menu groups not opening after a boosted change (owner report): stale cached sidebar.js; static JS/CSS URLs now carry ?v=<digest> (config.storage.VersionedStaticFilesStorage), DEBUG asset_version follows mtimes (2026-12-20)
- [x] Purchases list redesigned like the stock list: filter cards All/Mine/This month/Voided + owner month-spend card, table with header, date badge, phone cards (2026-12-20)
- [x] plan-018 Purchase payments: number ACQ-YYYY-NNNNNN, payment type / amount / due, colours, later payments, payment void; reviewed + 1 fix round; verified (2026-12-20)
- [x] Commit + push the 2026-12-19/20 work (login page, stock header, SPA navigation, static versions, purchases list, plan-018 payments + migration stock 0006, purchase form / page redesign, selling price, toasts): ae2c94b, pushed 2026-12-21
- [ ] Deploy ae2c94b to the VPS (needs `migrate` stock 0006; back up the VPS DB first) when the user says yes
- [ ] plan-018 owner items: R13 "nothing paid yet" switch for old (untracked) purchases? supplier credits lowering the due?
- [~] Storefront SPA (D0011 phase 2): ON HOLD, owner 2026-12-20 "storefront jevabe ache thakok"; only if asked again
- [x] plan-008 Build B part 1: B3 Customers + B4 Activity log (2026-12-17, office PC)
- [x] plan-008 Build B part 2 built: B1 Sendcloud adapter (API v3), B2 labels/webhook/purge/privacy/checks, B5 portal label UI + Carrier delivered filter, B6 i18n/e2e/docs; 2 review + fix rounds; Lighthouse customers 96/100, activity 97/100 (2026-12-18)
- [x] plan-008 Build B part 2: committed 0ea8833 + pushed; dev DB backed up + migrated (fulfilment 0002); VPS deployed and checked (2026-12-18)
- [ ] plan-008 M2: real Sendcloud label + webhook once the owner adds the keys
- [x] plan-011 Coupons built (C1–C5), reviewed, fix round 1, verified (2026-12-18)
- [x] plan-011: committed 93c274f + pushed, dev DB backed up + migrated (orders 0008, marketing 0001), VPS deployed and checked (2026-12-18)
- [ ] Owner: Sendcloud account keys (SENDCLOUD_PUBLIC_KEY, SENDCLOUD_SECRET_KEY, SENDCLOUD_SHIPPING_OPTION_CODE, SENDCLOUD_SENDER_ADDRESS_ID, optional SENDCLOUD_WEBHOOK_SECRET) in .env and .env.example → manual M2 (`.x/.test/plan-008-manual.md`, `docs/ops/sendcloud.md`)
- [x] plan-006 v2.3 written + adversarially reviewed (2026-12-15)
- [x] plan-006 built WP1-WP9, reviewer + security-auditor x2, fix rounds 1-2, ui checks (e2e 50, portal 24/24), Lighthouse (2026-12-16)
- [x] plan-006 committed a823d25 (2026-12-16); push when the user asks
- [ ] Owner: add PAYPAL_MODE, PAYPAL_CLIENT_ID, PAYPAL_CLIENT_SECRET, PAYPAL_MERCHANT_ID, PAYPAL_WEBHOOK_ID and PICKUP_PIN_KEY (empty) to .env.example (the only failing unit test)
- [ ] Owner (later): PayPal sandbox app keys in .env, then the manual run `.x/.test/plan-006-sandbox.md` (runbook docs/ops/paypal.md §3-5, cloudflared tunnel for webhooks)
- [ ] Owner: confirm Italian wording (Acconto vs caparra, "Togli" for Clear, "Storno", tu-form in the portal)
- [ ] BRD 02 §7 still mentions a "PDF receipt" (plan-006 decided no PDF): align the BRD
- [ ] plan-006 follow-ups: .x/.ai-suggest-me/plan-006-followups.md (webhook verify cap / local signature check, session_hash, fake fee/net, Lighthouse footer h5 + chip contrast)
- [x] plan-007 v1.0 written by architect (2026-12-16), saved to docs/plan-007/plan.md
- [x] plan-007: adversarial review done, R1–R26 folded in (v1.1, 2026-12-16)
- [x] plan-007: owner approved with every default Q1–Q7 (2026-12-16)
- [ ] Owner: Google Cloud OAuth web client + consent screen; add GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, CUSTOMER_ACCOUNTS_ENABLED, CUSTOMER_SIGNUP_OPEN to .env.example / .env
- [x] plan-007 built A1 W1 A2 O1 S3 P1 S1 S2 F0 I1; reviewer + security-auditor x2, fix rounds 1-2; unit 5073 passed (1 known .env.example fail); e2e account 51 + checkout 7; Lighthouse 6 pages ≥ 97/98 (2026-12-16)
- [x] plan-007 committed 2c299b9 (2026-12-16); push with a823d25 + ce1dfa9 when the user asks
- [x] plan-008 v1.0 written by architect (2026-12-17), saved to docs/plan-008/plan.md
- [x] plan-008: independent adversarial review done, R1–R14 folded in (v1.1, 2026-12-17)
- [x] plan-008: owner approved v1.1 with all Q1–Q11 defaults (2026-12-17)
- [x] plan-008 Build A built (A0–A5), reviewer + security-auditor x2, fix rounds FX1/FX2/FX3; unit 5614 passed (1 known .env.example fail); e2e 12 passed; Lighthouse a11y 100 / perf 96–98 (2026-12-17)
- [x] plan-008 Build A committed + pushed; dev DB `nrgift_dev` backed up and migrated (orders 0007, fulfilment 0001) (2026-12-17)
- [x] plan-006 a823d25, ce1dfa9, plan-007 2c299b9 pushed (2026-12-17)
- [x] VPS preview: Docker, shared edge proxy (D0010), NR Gift Shop at https://173.249.14.4 (LE IP cert), dev data copied, nightly dump cron (2026-12-17)
- [ ] VPS: media backup + off-server backup (plan-015 restic/gdrive); SMTP keys for mail; real OWNER_ALERT_EMAIL; hide `Server: gunicorn` header
- [ ] Owner: plan-008 manual checks M1–M4 (`.x/.test/plan-008-manual.md`; M3 = real tracking number per carrier)
- [ ] plan-008 follow-ups: `.x/.ai-suggest-me/plan-008-followups.md` (shop settings / team form-age token, access-log PII, carrier URLs, query budgets, ...)
- [x] plan-008 Build B: B1 ∥ B3 ∥ B4 → B2 → B5 → B6 (all built by 2026-12-18)
- [ ] plan-007: manual Google tests M1–M5 (docs/plan-007/manual-test.md) after the owner gives the OAuth keys
- [ ] plan-007 follow-ups → plan-008: owner revoke Verified, erasure override, FAILED webhook resolve, unlink Google, Google email change check (.x/.ai-suggest-me/plan-007-followups.md)
- [ ] Owner/accountant: may erased customers' names be wiped from finished orders (Q7 default = wiped)
- [x] plan-011: its trigger migration becomes orders 0007_coupon_guards on top of plan-007's 0006 body (noted in plan-011 change log by I1)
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
- [x] plan-010 hand-off: `hero_offer()` now returns the active offer (2026-12-23)
- [ ] plan-005: T08 provider-race test with plan-010; decide free shipping for Express; `uv lock` for hypothesis
- [x] plan-017 approved + adversarial review done; Build A (money screens) built and verified, not committed
- [x] plan-017 Build B built and verified (Users screens, identity hardening), not committed
- [ ] plan-017: Lighthouse mobile on Payments (gate Perf>=85, A11y>=90); security Low notes: reset-page timing oracle (A16), Shop info has no re-auth/alert
- [ ] plan-017 WPs: WP1 shop domain, WP2 accounts actors + owner user actions, WP3 settings screens, WP4 users screen, WP5 e2e + IT translations, WP6 docs (plan-005 F13/WP1, data-model, ROADMAP row)
- [x] plan-001 built (v1.3): WP0–WP10, review fixes applied, local checks green
- [ ] plan-001: verify Docker build/compose/Caddy/backup-restore and GitHub Actions on first push
- [ ] plan-001: run makemessages/compilemessages on a PC with gettext
- [x] plan-001 owner decisions P1–P6 answered (Django 6.1→6.2 LTS, Google Drive backup, Sentry EU, UptimeRobot, anonymise, customer 7 days)
- [x] plan-007: GDPR delete = anonymise (P5); customer session 7 days (P6) — both in docs/plan-007/plan.md §2.4, §2.17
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
- [x] 2026-12-25 plan-023 review (4 agents) + fix round (28 fixes, orders 0011); checks in RESUME.md.
- [x] Analyse demo templates
- [x] /x-init workspace
- [x] BRD 00–12 written and approved (2026-12-09)
- [x] Decisions 0001–0005 accepted
- [x] ROADMAP v1.0 (15 plans, 6 milestones)
- [x] Interview round 2: Q17–Q33 (BRD 00 §6.1), D0007 variants, BRD 13 AI chat, ROADMAP v1.1 (16 plans)

## Next (2026-12-21)
- [x] Owner OK on the plan-020 / plan-021 defaults (2026-12-21).
- [x] Build plan-020 (/orchestrate plan-020), then plan-021.
- [ ] Owner: add PICKUP_PIN_KEY to .env.example; VPS deploy (migrate stock 0006 + 0007).
