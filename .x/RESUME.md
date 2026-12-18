# Resume
_Last updated: 2026-12-18. plan-008 Build B part 2 (Sendcloud) is built, reviewed (2 fix rounds) and verified. **Not committed** (the user did not ask). The dev DB is not migrated to fulfilment 0002 yet._

## Current goal
plan-008 Portal operations (docs/plan-008/plan.md + change log 2026-12-18). Build A, Build B part 1 and Build B part 2 are all built. What remains is owner-side: Sendcloud keys → manual check M2.

## Where it stopped (2026-12-18)
- **Built in Build B part 2** (all uncommitted in the working tree, `git status` ≈ 68 entries):
  - **B1:** `integrations/sendcloud/` (Protocol, HTTP client, fake, signature). Uses **API v3**, because v2 is in maintenance mode since April 2026.
  - **B2:** `apps/fulfilment`:
    - `services/labels.py`: two-phase create, check again, PDF, void, orphan tick;
    - `services/webhooks.py` with the view `POST /fulfilment/sendcloud/webhook/`;
    - `services/purge.py`, `privacy.py` (rank 15), `checks.py` (E001 / E002 / W001), `carrier_status.py`, `tasks.py`;
    - migration `fulfilment 0002_sendcloudwebhookevent`. It also adds `Shipment.sendcloud_shipment_id`.
  - **Settings:** `SENDCLOUD_PUBLIC_KEY`, `SENDCLOUD_SECRET_KEY`, `SENDCLOUD_SHIPPING_OPTION_CODE`, `SENDCLOUD_SENDER_ADDRESS_ID`, `SENDCLOUD_WEBHOOK_SECRET`. Prod refuses partial keys and the fake client.
  - **B5:** `apps/portal/orders/views_labels.py` with routes label, label/lookup, label/void and label.pdf:
    - label states in `_shipment.html`;
    - the "Carrier delivered" filter on the orders list, with a row Deliver button;
    - `retrack` with `expected_shipment_id=0` for a Shipped order that has no live shipment;
    - `/portal/media/` refuses `fulfilment/labels/`.
  - **B6:**
    - Italian msgids: 29 + 13 merged via `.x/.tmp/merge_po_p8.py` with JSON files `.x/.tmp/p8_msgids_b2*.json`. The collector is `.x/.tmp/collect_b2.py` and reports 0 missing.
    - Docs: new `docs/ops/sendcloud.md`; updated `data-model.md` §8, `ROADMAP.md` (plan-004 now marked built too), `docker/prod.env.example`, `docs/ops/deploy.md`, `.x/.test/plan-008-manual.md` (M2) and the plan change log.
  - e2e: `tests/e2e/test_customers_activity_ui.py`, 4 tests.
- **Reviews:** reviewer + security-auditor on B1+B2 and on B5. No blocker, critical or high. Fix round 1 was backend, fix round 2 was portal and hardening. Details are in the plan change log.
- **Left over:** `.x/.ai-suggest-me/plan-008-followups.md`, section "Build B part 2". It covers:
  - the partial status-id list;
  - English refusal detail text;
  - the bare-IP webhook;
  - a flaky about-page test, not ours.
- **Servers:** the dev server (8000) and the e2e server (8001) were stopped by Claude before the PC shutdown the user asked for.
- **e2e DB `nrgift_e2e_run`:** migrated to fulfilment 0002. `.x/.tmp/e2e_settings.py` now has Sendcloud with the fake client.

## Next steps
1. **Commit + push** Build B part 2, when the user asks. The suggested message is "feat: plan-008 Build B part 2 (Sendcloud labels, webhook, carrier-delivered filter)". Never `git add` `docs/user pass.txt`.
2. **Dev DB `nrgift_dev`:** back it up first with `PYTHONPATH=. .venv/Scripts/python .x/.tmp/backup_dev_db.py <file>`, then `manage.py migrate`. That applies fulfilment 0002. Until then the new code fails on order pages: the column `sendcloud_shipment_id` is missing.
3. **VPS:** after the push, if the user wants the client to see it, run `ssh -i ~/.ssh/nrgiftshop_vps -o IdentitiesOnly=yes deploy@173.249.14.4 /srv/apps/nrgift/deploy/update.sh`. Migrations run in the image's entrypoint/compose; check this with `docs/ops/deploy.md`. Sendcloud stays off there with no keys, and the label UI is hidden.
4. **Owner:**
   - Sendcloud keys → M2 (`docs/ops/sendcloud.md`, `.x/.test/plan-008-manual.md`);
   - `.env.example` keys (the only failing unit test; it now also lists the SENDCLOUD keys);
   - Google OAuth keys.
5. **Next plan:** plan-011 Coupons, once the owner answers Q1–Q7 or accepts the defaults. The ROADMAP order also allows plan-009 or plan-010 to be written first.

## Open questions for the user
- Commit and push Build B part 2? Deploy to the VPS?
- Older ones are still open:
  - the shop settings / team page form-age gap;
  - the `late` refund decision;
  - plan-007 Verified / erasure questions;
  - Italian wording.

## How to verify (last real results, 2026-12-18, this PC: no `uv`, use `.venv/Scripts/...`)
- **Static:**
  - `ruff check .`: clean.
  - `ruff format --check .`: 788 files.
  - `mypy`: 166 files clean.
  - `lint-imports`: 5 contracts kept (new: only `apps.fulfilment` imports `integrations.sendcloud`).
  - `manage.py check`: only accounts.W001.
  - `makemigrations --check`: no changes.
- **Unit:** `TEST_DB_NAME=test_p8_b2_final .venv/Scripts/python -m pytest -q -p no:cacheprovider --ignore=tests/e2e` gave **5886 passed, 1 failed, 1 skipped** (12 min, machine busy). The failure is only `test_env_example_lists_every_settings_key`. After the last msgid merge, `apps/portal apps/storefront apps/fulfilment` + the i18n tests gave 2137 passed and 1 failed: the flaky `test_about_has_no_demo_makers_or_fake_stats`, which passed alone and is in the follow-ups.
- **e2e:**
  - Start the server: `PYTHONPATH=".x/.tmp;." DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python manage.py runserver 8001 --noreload`.
  - Then run `E2E_BASE_URL=http://localhost:8001 E2E_OWNER_PASSWORD="$(tr -d '\r\n' < .x/.tmp/e2e_pw.txt)" .venv/Scripts/python -m pytest -q -p no:cacheprovider -m mobile tests/e2e/test_customers_activity_ui.py tests/e2e/test_orders_ui.py tests/e2e/test_mobile_layout.py -k "customers or activity or orders_ui or ops"`.
  - Result: **16 passed**.
- **UI check:** Python Playwright, because the MCP browser was not installed. Scripts are `.x/.tmp/p8b2_*.py`, screenshots are in `.x/.tmp/p8b2-shots/`.
  - The full label flow passed: create → print (headers no-store, nosniff, CSP sandbox) → void → create → Mark shipped → signed webhook 11 → order stays Shipped → Carrier delivered filter → staff Deliver.
  - At 360, 390, 768 and 1280: no horizontal scroll, taps ≥ 44 px (desktop exception only), no console errors.
- **Lighthouse mobile** (owner, e2e server, 3 runs, median):
  - `/portal/customers/`: perf 96, a11y 100.
  - `/portal/activity-log/`: perf 97, a11y 100.
  - JSON is in `.x/.tmp/lh/p8b2_*.json`.
- **Not tested:** real Sendcloud (M2), and the webhook URL on the bare-IP VPS.

# History (older sessions)
## 2026-12-17 — plan-008 Build A + Build B part 1, VPS preview (pushed up to 8fc65bf)
- Build A (A0–A5) built, reviewed twice, committed 17b917d + pushed; Build B part 1 (customers + Verified, activity log) e7c6356 pushed.
- VPS preview live at https://173.249.14.4 (D0010 edge proxy, runbook docs/ops/deploy.md); runs main up to 68cae5a. Logins only in `.x/.tmp/vps_logins.txt` (owner `admin` set to a weak password at the user's request on 2026-12-18; replace before go-live).

## 2026-12-16 — plan-007 Customer accounts, committed 2c299b9 (not pushed)
- Built A1 W1 A2 O1 S3 P1 S1 S2 F0 I1; reviewer + security-auditor x2, two fix rounds. Unit 5073 passed (1 known .env.example fail); e2e account 51 + checkout 7; Lighthouse 6 account pages perf 97–100 / a11y 98.
- 2026-12-17: dev DB backed up (`.x/.tmp/backup/nrgift_dev_2026-12-17_before_plan007.dump`) and migrated to accounts 0005, catalogue 0002, orders 0006, socialaccount 0001-0006.
- Owner still to do: Google OAuth keys → manual M1–M5 (`docs/plan-007/manual-test.md`).
## 2026-12-16 — plan-006 PayPal, committed a823d25 (not pushed)
- Built WP1-WP9: `integrations/paypal/` (Protocol, HTTP client, fake, redaction); `apps/payments/` (gate = only writer via `ledger_paypal.py`, attempts, refunds, webhooks, reconcile, sweep, alerts, `paypal_check`, checks E001-E003, ticks); storefront pay page + `.pay-box` on the A done page; portal money screens + QR collect; mails `payment_received`, `order_refunded`; runbook `docs/ops/paypal.md`, manual list `.x/.test/plan-006-sandbox.md`.
- Two review rounds, all fixed; residual: shared webhook verify cap (`.x/.ai-suggest-me/plan-006-followups.md`).
- Last results then: unit 4541 passed, 1 failed (.env.example); e2e `test_paypal_ui.py` 50 passed; portal money layout 24/24; Lighthouse QR pay 98/98, tracking 99/95.
- Owner still to do: sandbox keys in `.env`, then the manual sandbox run with a cloudflared tunnel.
## 2026-12-15 (late) — where to continue
- plan-005 Build B is committed (24ecf91, ROADMAP fbe491c) and pushed with this commit.
- **plan-011 Coupons** written: docs/plan-011/plan.md (v1.1). Architect design + independent adversarial review ("approve with amendments", R1–R17 folded into the "Review amendments v1.1" section, which overrides the text above it). Nothing built yet.
- NEXT on any PC:
  1. `git pull`, `uv sync`, `uv run python manage.py migrate`.
  2. Owner answers plan-011 Q1–Q7. Recommended defaults are in the plan: re-auth yes except Pause/End now; Express free yes; generic "Not valid"; minimum on the whole subtotal; recipients by email + account; staff sorry coupon later; coupon below the free-ship threshold still applies, with a note.
  3. Then `/orchestrate plan-011` (C1 orders seams → C2 apps.marketing → C3 storefront ∥ C4 portal → C5 i18n/mobile/docs).
  4. The user also planned plan-006 PayPal work (needs sandbox keys in .env, set by the user; plan-006 v2.2 alignment + adversarial review first). Ask which comes first.
- No servers left running from this project. Never `git add` `docs/user pass.txt`.

## 2026-12-15 — plan-005 Build B (storefront side), committed 24ecf91
- Breakdown: docs/plan-005/build-b.md (B1 cart domain + checkout keys + gate + URLs, B2 emails, B3 cart UI, B4 checkout/done/tracking/resend-link).
- New: orders migration 0005_cart (applied on nrgift_dev and nrgift_e2e_run). Settings: LEGAL_VERSION, ORDERS_CHECKOUT_DEV_PREVIEW (dev only; prod refuses it), dev.py STOREFRONT_CART_ENABLED = True. Prod checkout stays closed (ORDERS_CHECKOUT_OPEN False, E002 unchanged).
- URLs (IT): /it/carrello/, /it/cassa/, /it/cassa/fatto/<n>/, /it/ordine/<n>/, /it/ordine/nuovo-link/.
- A/B orders end on "Pagamento non ancora disponibile" (no pay button, D0006). Option C sends the placed mail + shop alert.
- Found in the browser and fixed: `Referrer-Policy: no-referrer` made browsers post forms with `Origin: null` -> Django CSRF 403. Form pages now send `same-origin`; only the `?t=` token redirect keeps `no-referrer`. Card add button was a nested form inside the shop GET filter form -> now an hx-post button. htmx `attributesToSettle` without `style` (CSP). Checkout re-quote trigger moved off the form (htmx validates forms).
- Translations merged with .x/.tmp/merge_po.py (args: JSON files from agents).
- Checks (real): ruff, format, mypy 109 files, lint-imports 3 kept, makemigrations clean; unit 3844 passed, 1 known fail (.env.example PICKUP_PIN_KEY); e2e 282 passed, 3 fails = 2 login 429 flakes (pass after clearing buckets) + test_phone_list_loads_more_while_scrolling[site] (portal, flaky on e2e data, not touched).
- Follow-up round (same day, user: "fix what is left"): resend-link padded to a fixed minimum time (ORDER_LINK_MIN_SECONDS 0.6); portal htmx-config attributesToSettle without style; DRAFT terms of sale page /it/condizioni-di-vendita/ (/en/terms-of-sale/) linked from checkout consent + footer (needs owner/legal approval: go-live blocker stays); plan-006 hand-off note in docs/plan-006/plan.md; real bug fixed in static/portal/catalogue.js (scroll-up load could stall: scroll listener re-runs checkWindow).
- Lighthouse mobile (dev server, e2e DB): /it/cassa/ perf 95 a11y 95 · /it/ordine/<n>/ 100 / 98 · /it/condizioni-di-vendita/ 99 / 98.
- Final checks: ruff, format, mypy, lint-imports, makemigrations clean; unit 3852 passed (1 known .env.example fail); e2e 282 passed + 7 login-429 flakes that passed on rerun.
- e2e DB tip: after e2e orders expire, the 24 h strike rule (V18) blocks new orders from 127.0.0.1. Run `PYTHONPATH=".x/.tmp;." DJANGO_SETTINGS_MODULE=e2e_settings uv run python .x/.tmp/e2e_reset_orders.py` before e2e (e2e DB only).
- NEXT: user decides commit/push. Still owner: PICKUP_PIN_KEY in .env.example, terms + privacy text approval, Express free shipping.


## 2026-12-14 — plan-003 Storefront (was the current goal)
plan-003 Storefront (docs/plan-003/plan.md), approved 2026-12-14 with all 17 owner-question defaults. Built, reviewed, committed and pushed (3b5cefa). The user continues on the home PC.

## Where it stopped (2026-12-14)
- WP0-WP7 built (pushed in 3b5cefa): apps/storefront (views package, selectors, forms, context processor, templates, CSS/JS), apps/content (ContactMessage, contact service, purge task, migration 0001), public selectors in catalogue/stock/orders, ShopSettings whatsapp/instagram/facebook (shop migration 0005), seed_demo_stock command, IT/EN translations (.po/.mo via polib), e2e test_storefront_ui.py.
- Review round done (reviewer, security-auditor, ui-verifier). Fixed:
  - contact: honeypot -> validate -> too-fast check (an empty fast submit now shows errors, not a fake "thank you"); a re-rendered form keeps the posted `ts` (quick resubmit is saved); the shop-wide `contact:all` bucket counts only posts the per-client limits allowed; the email rate key is an HMAC with IP_HASH_SALT; no shop email + no owner -> OWNER_ALERT_EMAIL, else a warning log.
  - shop price inputs: step 0.01, unlocalised value (`floatformat:"-2u"`).
  - seed_demo_stock refuses when `settings.IS_PRODUCTION` (set in prod.py), even with --force.
  - product view uses `require_safe` (HEAD works).
  - "Only %(n)d left" is a plural (it: rimasto/rimasti).
  - CSS: footer summaries 44 px, centred breadcrumb links, occasion label gap, contact page without shop details shows the form alone (`.contact.solo`).
- Compact footer (owner asked twice, 2026-12-14): max 5 links per column + "Vedi tutti →", empty "Il negozio" column hidden, logo beside the text, link rows 28 px (tablet/desktop) and 36 px (phone accordion, head 44 px). tests/e2e/test_mobile_layout.py allows 24 px (WCAG 2.5.8) for footer links at every width (footerMinTap). Footer height: 360 px 623 -> 278 (closed), 768 px 715 -> 351, 1280 px 486 -> 278. e2e layout + storefront_ui 64 passed.
- Compact hero + offer card (owner 2026-12-14): hero padding/type smaller (1280 px hero 348 px tall, 360 px 630 px with the card). Offer card on the right (stacks under the text on phones): tag, title, live countdown (static/storefront/js/countdown.js, removes the card at 0), 3 items with sale prices. `selectors/offer.py hero_offer()` = None until plan-010; dev.py sets STOREFRONT_DEMO_OFFER = True (works only with DEBUG) to show a demo offer. storefront unit 218 passed, e2e layout + storefront_ui 64 passed.
- Photos (2026-12-14, committed and pushed): dev + e2e DBs ran `seed_demo_catalogue --refresh-images` (97 Unsplash photos, 52 products, 15 terms; occasion "grazie" has no photo in the seed). Static banner photos from the design demo: static/storefront/img/hero.jpg + hero-sm.jpg (hero background under a red veil, until plan-009 banners) and promo-boxes.jpg / promo-new.jpg (home promo tiles, darker overlay). e2e DB: run `.x/.tmp/e2e_relink_images.py` after a refresh (the e2e variant product shares files). Another PC must run `--refresh-images` itself (media is not in git).
- Rejected after checking: reviewer m2 (card vs product "sold out" with an active unpriced variant). The DB CHECK `cat_variant_active_needs_price` makes that state impossible.
- Not done (in .x/.ai-suggest-me/plan-003-followups.md): duplicate WishlistIdsForm, token replay (L1), search rate limit (L2), suggest ranking, `?v=` on the language switch, and others.

## Next steps
1. On a new PC: `git pull`, `uv sync`, `uv run python manage.py migrate` (shop 0005, content 0001), `seed_demo_stock` (dev DB), then `runserver` and open /it/. Never `git add` `docs/user pass.txt` (untracked on purpose).
2. Owner items: add `PICKUP_PIN_KEY=` to `.env.example` (the only failing unit test); approve the privacy page placeholder text and the Italian wording ("Gratuita" etc.).
3. Next plan in ROADMAP order (needs the user's go).

## Open questions for the user
- Privacy page text is placeholder: needs owner / legal approval.
- AI provider API for plan-016; Q23 VAT regime (accountant); Q8 real company data (plan-015 go-live).
- CSV export decimal format; `.mcp.json` question; first GitHub Actions run not checked yet.

## How to verify (last real results, 2026-12-14)
- ruff check: clean; ruff format --check: 477 files formatted; mypy: success (98 files); lint-imports: 3 kept; makemigrations --check: no changes.
- `TEST_DB_NAME=test_nrgift_main uv run pytest apps tests --ignore=tests/e2e -q`: 3690 passed, 1 skipped, 2 failed before the m2 revert (the reverted test + the known PICKUP_PIN_KEY .env.example test). After the revert, apps/stock + storefront + content: 677 passed.
- e2e: DB nrgift_e2e_run, server `PYTHONPATH=".x/.tmp;." DJANGO_SETTINGS_MODULE=e2e_settings uv run python manage.py runserver 8001 --noreload`; clear buckets with `.x/.tmp/e2e_clear_cache.py` (same env); run `E2E_OWNER_PASSWORD="$(tr -d '\r\n' < .x/.tmp/e2e_pw.txt)" E2E_BASE_URL=http://localhost:8001 uv run pytest tests/e2e -m mobile -q -p no:randomly`: 269 passed, 4 failed (portal login rate-limit flakes) -> those 4 passed on re-run after clearing buckets.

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

- 2026-12-10 office PC: sidebar v3 (larger, modern) appended at the end of static/portal/portal.css: width 264 / rail 68, rows 44 px, group heads 15 px, pages 14.5 px, icon tiles 32 px (Home too), count pills. Two e2e tests in tests/e2e/test_portal_shell.py updated to the new sizes. Uncommitted. portal.css now has several layered sidebar blocks; consolidating them is a follow-up.

## 2026-12-10 — products list v3 (uncommitted)
- `static/portal/combo.js` (new): searchable keyboard dropdown for `select[data-combo]` and any portal select with > 8 options (ArrowDown/Up, Enter, Esc, Tab, type-to-filter; native select stays hidden and is submitted).
- Products list header redesigned (title + count pill, Select / Export / New; filter card with search, 4 combos, Table|Site view); hover motion; row hover.
- PAGE_SIZE 50 -> 20 with a numbered pager (`_pager.html`, `views.products._pager`, Django get_elided_page_range); user asked for NO infinite scroll on lists. `_load_more.html` and the HTMX load-more fragment path were removed.
- Rows per page menu (20/30/50/100/500) next to the pager: preference `products.per_page` (apps/portal/selectors.py REGISTRY), POST `portal:product_per_page_pref`, `select[data-autosubmit]` in catalogue.js.
- combo.js draws options in chunks of 50 and draws more on list scroll ("scroll pagination only in dropdowns", user rule).
- Dark mode softened (bg #24221f, card #2d2a27).
- "No match" msgid added (IT: Nessun risultato) via polib. e2e bulk price test made language-neutral.
- Checks: ruff clean, all unit tests 745 passed, e2e 63 passed.
- Data grid v4 (`table.p-dg` in `.p-dg-wrap`, CSS block "Data grid v4" at the end of portal.css): sticky header with sort arrows, 44px thumbs (gift placeholder), SKU tag, category chip, right-aligned price with sale badge (card.sale_pct), dot status pills, SVG pencil, whole-row click (catalogue.js), row hover. Phone = cards; 768-1199 hides variants / Demo / old price.
- Pager, rows-per-page and sort headers swap `#p-results` in place (hx-boost + hx-select, `show:none`, `scrollIntoViewOnBoost:false`): no reload, scroll position kept, URL pushed, focus to current page.
- Checks after this: ruff clean, unit 747 passed, e2e 64 passed.
- Demo photos: `seed_demo_catalogue --refresh-images` (loader.refresh_demo_images) downloaded 97 Unsplash photos; 52 demo products + 15 terms now have real photos (were bordeaux placeholders). Demo-only, keeps old photos if a download fails.
- Amounts: English everywhere, `€1,240.00` (core.money.format_eur; `money` filter ignores lang). MoneyField shows `49.90`; parse_money accepts English and Italian typing, refuses `1,240` / `1.240`. CSV export left Italian-Excel style (`;`, decimal comma) on purpose: ask the owner.
- Checks: unit 758 passed, e2e 64 passed (two full runs; one earlier full run had 2 pager-test failures that did not repeat).

## 2026-12-10 — sidebar v3.1 (smaller)
- portal.css: "sidebar v3.1" block appended (desktop ≥1024): side 248px, rows 14px / kids 13.5px, profile footer one slim row (~52px, avatar 30px, theme btn 34px), rail flyout 212px, profile menu 236px.
- e2e flake fixed: pager tests depended on the e2e owner's stored rows-per-page; helper `start_at_twenty_rows` in tests/e2e/test_portal_shell.py resets it. Full e2e 64/64 with the pref deliberately set to 100 first.

## 2026-12-10 — products list v5 size scale
- portal.css "Products list v5" block: phone compact cards (thumb 56, name 14.5; inputs stay 16px for iOS); desktop ≥1024 one size everywhere (text 13–13.5, thumbs 40, controls 34px). User: font must be the SAME on every screen size (no bigger fonts on big screens).
- Note: old `.p-table td:not(...)` rule pins cell text at 12.5px; price size is set on `.p-col-price .p-price` directly.
- e2e 64/64.

## 2026-12-10 — sign in with email OR username
- User model: optional `username` (max 30, `^[A-Za-z0-9][A-Za-z0-9._-]{2,29}$`, NULL when unset, unique on Lower(username)); migration accounts 0002 (applied on dev DB).
- allauth: ACCOUNT_LOGIN_METHODS {"email","username"}, USERNAME_FIELD "username", ACCOUNT_FORMS login -> apps/accounts/forms.LoginForm (label "Email or username", autocomplete=username). Adapter.populate_username does nothing (never invents one).
- services: create_owner/create_staff(username=...), set_username(), DuplicateUsernameError; create_owner --username.
- Tests: apps/accounts/tests/test_username_login.py. Unit 775 passed, e2e 64/64.
- Dev DB has a second owner with username `admin` (weak dev-only password chosen by the user, set directly). Never do this in prod.

## 2026-12-10 — phones: scroll loading on the product list
- `_more.html` (#p-more, class .p-loadmore — NOT .p-more, that name is the <details> on the edit page) appends the next page into #p-rows / #grid; hidden ≥768 px. Pager hidden on phones with JS.
- Also fixed: per-page dropdown showed the native select after a swap (htmx settle resets `class`); CSS now hides `.p-combo > select`.
- Unit 776 passed, e2e 66/66.

## 2026-12-10 — product search filters while typing
- list.html: search input has hx-get (trigger `input changed delay:350ms, search`, hx-sync replace) swapping `#p-list` (new wrapper around results/empty states); oob `#p-count,#p-export,#p-view-next`; URL pushed. catalogue.js drops empty params on htmx:configRequest.
- Unit 777 passed, e2e 68/68.

## 2026-12-10 — phones: bottom bar only, one-row products toolbar, new More sheet
- topbar.html removed (git rm); below 1024 px `--top-h: 0`. Account (avatar, name, language, theme, password, 2FA, view site, log out) moved into the More sheet (bottom_bar.html), which now shows every menu page as icon tiles (`.p-ms-*`). Quick add uses the same tiles.
- Products on phones (<768): [search][table|site][filter] in one row; filter button opens `.p-filters.is-pop` popover with filters + Select + Export (`#p-export-m`, also oob-updated by live search). Outside tap only closes it (capture-phase click). Header keeps only New on phones.
- New icons: lock, shield, external, logout, globe, filter. Placeholder now "Name or SKU".
- Unit 777 passed; e2e 69 (last full run 68/69, the one failure fixed and re-run).

## 2026-12-10 — phone scroll window (not committed yet)
- Phones: products list keeps at most ~100 items (data-keep on #p-more). Next page appended near the end;
  whole pages far off screen (> 1 screen + 400 px) are removed; a `.p-loadless` box above the list loads
  earlier pages when scrolling up. The visible row never moves (anchor + scrollBy, overflow-anchor:none).
  Pages with a ticked checkbox are never removed. Fetch + DOMParser in catalogue.js (no htmx for this).
- Context: `pager.page_url/number/pages` in views/products.py `_pager`. New msgid "Loading previous products…".
- Checks: ruff, mypy, unit 777 passed, e2e mobile 69 passed. `.x/.tmp/windowjump.py` measured 0 px jumps.

## 2026-12-10 — More sheet head + phone search corner button (not committed yet)
- Bottom sheets: head (grab handle drawn as ::before) sticks at the very top, full width; no gap above it.
- Products list, phones: scrolled past the filter bar, `.p-findfab` (search icon) shows top-right; tap ->
  bar floats at the top (`.p-filterbar.is-float`, search focused, Filters popover as before) with
  `.p-findhide` (chevron up) to tuck it away; back at the top the bar returns to its place.
  `.p-findslot` keeps the bar height (no jump). JS: catalogue.js `initFind`. New msgids: Search and filters,
  Hide search. Search box is 112 px wide at 360 (placeholder cut) — acceptable, user not asked.
- Checks: ruff, mypy, unit 777 passed; e2e mobile 69 + new 2 passed (full run 71: 69 + 2 fixed and re-run).
- v2 (same day): floating bar is joined to the top edge (top: var(--vv-top), full width, round bottom
  corners); --vv-top follows visualViewport.offsetTop (browser bar / iOS keyboard). A search from the
  floating bar scrolls to the top, so the bar docks in place with text + caret kept. e2e mobile 71 passed.
- Note: Playwright screenshots leave empty style="" attributes; a later htmx settle then logs a CSP
  error. Only in scripts that take screenshots mid-flow; not in real use (checked without screenshots).
- v3: floating bar hides the view switch (.p-seg); search box takes the room (~230 px at 360).

## Handoff 2026-12-10 (continue on another PC)
- All work above is committed and pushed to origin/main.
- On a new PC: README "Start on a new PC" (own .env, own PostgreSQL, migrate, seed). The dev user
  `admin` and the e2e owner live only in this PC's database: create them again there
  (`create_owner --username ...`) and keep the e2e password in `.x/.tmp/e2e_pw.txt` (not tracked).
- Not in git on purpose: `docs/user pass.txt` (untracked, may hold passwords).
- Open: CSV export decimal format question; first GitHub Actions run; plan-003 Storefront (write, build
  only on the user's go); makemessages/compilemessages on a PC with gettext; `.mcp.json` question.

## 2026-12-11 — product edit page v3, category screens, slim top bar
- Product edit (`templates/portal/products/edit.html`) has two layouts, chosen per user with the **Page | Form** switch in the top bar (preference `products.edit_layout`, POST `portal:product_edit_layout_pref`, default `page`):
  - `page`: looks like the shop product page (gallery with a big first photo + add-photo tile, "Shop › category" select, New/Bestseller ticks, big name, short text, price box, options & variants panel, SKU/weight, then description/contents/origin). One IT|EN switch for all texts. Settings (status, classification, shop card) sit in a row below.
  - `form`: the earlier two-column card layout (kept on purpose, the user asked).
  - Fields carry `form="product-form"` (set in `ProductForm.__init__`) so they can sit anywhere on the page; the single Save is `button[type=submit][form=product-form]`.
  - Switching layout reloads the page: unsaved edits are lost (said in the tooltip).
- Photos: the add-photo tile is part of the grid and uploads on change (no Upload click). Options & variants panel and variant page restyled. `.p-c-variants` is a container (`container-type: inline-size`), its inline grids react to its own width.
- Categories / occasions / recipients: list = cards (photo, IT name + EN name, count, ↑↓), 2 columns ≥1024; form = Names card + Image card (preview via FileReader/`data:` because CSP has no `blob:`; `[data-imgbox]` in catalogue.js) + Shop card; **Save, Cancel and Delete are in the top bar** (`button[form=term-form]`). The Delete confirm page is unchanged.
- Sticky top bar `.p-edithead` is slim (desktop fine pointer 41 px, touch keeps 44 px taps), title is one line with ellipsis.
- Product page design is built from BRD 01 §2; match it with the real shop page when plan-003 is built.
- Checks: ruff clean; `apps/portal` unit tests 450+ passed. `test_bulk_activate_reports_skipped_with_reason` fails only in a full run (passes alone): cause not investigated.
- e2e after these changes: `-m mobile --browser-channel chrome` **71 passed** (2026-12-11, fresh DB `nrgift_e2e_run`, port 8001). One test (`test_variant_form_adds_a_variant_for_the_option_values`) failed once in a partial run and passed alone and in the full rerun: timing flake. Category e2e test now opens "Advanced" before filling the slug.
- How the e2e server ran without reading `.env`: `.x/.tmp/e2e_settings.py` (git-ignored) = dev settings with `DATABASES['default']['NAME']='nrgift_e2e_run'`; created with `CREATE DATABASE` through Django as role nrgift, then `migrate`, `createcachetable`, `create_owner --email e2e-owner@example.it --password E2e-Owner-Pass-12345`, `seed_demo_catalogue --images=placeholder`; run `PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings manage.py runserver 8001 --noreload`.
- Not done: reviewer / security-auditor on sidebar v2 + edit page v2 (photo upload, image delete, layout pref); independent architect review of plan-002 price/delete rules; Lighthouse; Delete confirm page restyle.

## 2026-12-11 (later) — plan-002 step 1 finished: reviews and fixes
- Delete confirm pages (product, category/occasion/recipient) share one look (`.p-confirm`).
- Flaky `test_bulk_activate_reports_skipped_with_reason`: cause was `PortalLanguageMiddleware` leaving the
  language active after a request; now `translation.override` (and the test pins Italian).
- reviewer + security-auditor + architect (independent) ran on the portal diff and the catalogue rules.
  Fixed: variant edit page stale check (`loaded_at`; `update()` paths bump `updated_at`), HTMX panel
  actions no longer refresh the page's `loaded_at` when someone else saved (`apps/portal/middleware.py`
  `PageStateMiddleware`, header `X-Loaded-At` from htmx-setup.js), `parse_money` (round first, sign,
  groups, exponent, size) and `check_price_pair` limits, 44 px taps on touch, Save with a required field
  in a hidden IT/EN tab opens that tab, layout switch asks before dropping edits, quick-add icons.
- Open items and owner questions (H2 label/price rule, 30-day lowest price, hooks for later plans):
  `.x/.ai-suggest-me/plan-002-review-2026-12-11.md`. No independent architect re-review after the fixes.
- Checks: `apps` unit 802 passed + 1 skipped, ruff, mypy, lint-imports clean; e2e `-m mobile` 71 passed.

## 2026-12-14 — plan-005 Build A (backend) built, committed, pushed
- plan-005 v2.2 (docs/plan-005/plan.md) is the spec. Build A = `apps/orders` backend + stock reservations
  (apps/stock/services/reservations.py) + RateBucket/ratelimit (core) + CustomerProfile (accounts) + new shop settings
  (order limits, expiry minutes/hours, ShippingMethod.cost_to_shop). Build B (cart, checkout UI, tracking, emails,
  rate-limit views, e2e) waits for plan-003 (storefront).
- Owner defaults adopted: Q1 Build A -> plan-003 -> Build B; Q2 no PDF receipt; Q3 max 1 open C order and total <= pay_later_limit;
  Q4 no cancellation fee kept; Q5 an Expired order is never revived (late money is refunded).
- Checked: ruff, ruff format, mypy (88 files), lint-imports (3 kept), makemigrations --check, manage.py check; full suite (agent run)
  3432 passed, 222 skipped (e2e). reviewer + security-auditor found no Blocker/Critical; fix round 1 done.
- KNOWN FAILING TEST: `test_env_example_lists_every_settings_key` until `.env.example` gets the line `PICKUP_PIN_KEY=`
  (the deny rule blocks Claude from editing `.env.example`; the owner adds it by hand). Prod needs a PICKUP_PIN_KEY of >= 16 chars.
- Open: T08 provider-race test (offers, plan-010); `test_races.py::test_t04...` flaked once (5 reruns green); Express gets free shipping
  (owner has not decided); `place_order` does not read ORDERS_CHECKOUT_OPEN (the Build B view must); LEGAL_VERSION setting (Build B);
  owner-alert email/Telegram use the generic template (Build B adds real ones); `uv.lock` not refreshed after adding `hypothesis` (run `uv lock`).
- Other PC: `git pull`, `uv sync` (add hypothesis), `manage.py migrate` (new migrations: accounts 0004, core 0002, shop 0004,
  stock 0004/0005, orders 0001-0004), set PICKUP_PIN_KEY in `.env`.

## 2026-12-15 — Lighthouse image fixes (plan-003)
- Storefront images now WebP: `logo-120.webp` (header/footer/menu/portal/favicon), `logo-640.webp` (about/home), `hero(.-sm).webp`, `promo-*.webp`; old .jpg hero/promo deleted; hero preload in home.html.
- Lighthouse mobile (1 run, dev server; gzip on in a throwaway run): home 75 -> 80 (83 with gzip), shop 88 -> 91, product 76 -> 78. Gate is perf >= 85, a11y >= 90 (a11y 94-98 everywhere). Home and product still below the gate: 5 render-blocking CSS files, term/occasion images have no small variant (needs model + migration). Re-measure after Build B pages exist, in CI (`lhci`) or behind Caddy.
- NEXT: plan-005 Build B (cart, checkout, tracking, emails, rate-limit views). Owner approved the order "Lighthouse first, then Build B".
- Still open for the owner: add `PICKUP_PIN_KEY=` to `.env.example`; Express free shipping decision.
- Other PC: `git pull`, `uv sync`, `uv lock` (hypothesis), `manage.py migrate` (content 0001, shop 0005 are new), `runserver`.
