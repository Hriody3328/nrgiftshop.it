# Resume
_Last updated: 2027-01-02 (home PC). **Latest: whole storefront + customer area redesigned in the look of the home page, pushed and LIVE on the VPS at `2b52879`.** Earlier notes below still hold._

## 2027-01-02 home PC (later): test site demo.nrgiftshop.it built and live
- Owner: "demo.nrgiftshop.it banate hobe, test database, sob kora jay". Runbook `docs/ops/demo.md`. `prod.py` is now `server.py` (hardening) + `prod.py` (money rules); `demo.py` = sandbox, open checkout, no mail. Independent review done, findings fixed. Full suite: 9504 passed.
- Checked on the server: order placed on the demo, live order count unchanged, `reset` run.
- **Open:** owner runs `deploy/push_env.py --demo` (PayPal sandbox keys), then first payment with a sandbox Personal account; Google redirect for the demo (optional).

## 2027-01-02 home PC: every storefront page and the customer area in the home look (commit `2b52879`, deployed)

- Owner 2027-01-02: the shop page top band (breadcrumb, title, category pictures) is **hidden for now**. It is kept in `templates/storefront/shop/_head.html`; the note in `shop/page.html` says how to show it again.
Owner asked: follow the home page design on all other storefront pages, modern and user friendly, customer panel too. No migration, no setting, no money / stock rule changed.
- **Shop:** cream band with category pictures, title follows the filter, removable filter tags (`apps/storefront/shop_filters.py`). **Product:** framed buy box, card message folded, sticky buy bar on phones / tablets (`[data-buybar]`, `product.js`). **Cart / checkout / done:** three steps, numbered sections, promises. **Contact, About, info and legal pages, login, 404 / 403:** same look (legal texts untouched, CSS only).
- **Customer area:** `account/layout.html` + `_nav.html` (side menu, pills on phones), overview with counts, recent orders, address, help; order page with four steps (`order_progress.py`) and photos (`tracking_view` lines carry `thumb`); addresses, settings, returns, privacy pages.
- Shared pieces at the end of `utilities.css`; `account.css` rewritten. IT strings added to the .po / .mo.
- Independent review: one real bug (double tap on the buy bar added two) fixed with `hx-sync="this:drop"` + e2e test. Flaky coupon test ("99" in a random token) fixed.
- Checks: full unit suite 9489 passed, 1 failed (a new test with a wrong field name, corrected; storefront + that file rerun: 868 passed); e2e storefront, account, cart, checkout, returns, offers, coupons, PayPal, banners, legal, mobile layout green after fixes; ruff, mypy, import contracts clean; looked at 360 to 1920 px. Lighthouse not run.
- Also uncommitted: `deploy/push_env.py`, `.x/.memory/vps.md`. Never commit `docs/user pass.txt`.
- Waiting for the owner: commit + push + deploy; which PC has the right catalogue.

## 2026-12-31 home PC: customer Returns pages, few entries, every screen (COMMITTED + PUSHED)
Owner's request: return entry and view modern, easy on every screen, few entries. No migration, no setting, no change in a service, money or stock rule.
- **New return** (`returns/views_new.py`, `return_selectors.find_returnable`): lists recent returnable sales; typing searches number, name, email, phone, SKU, product; one product starts at 1 piece; tap a product to add it; Everything; reason buttons; "Save & check" goes on to Receive (owner), staff get the return waiting for approval.
- **Receive:** All to stock / All damaged, "Save & refund" (owner; password gate unchanged; boosted post answers 204 + HX-Redirect so the message survives).
- **View:** steps, "what to do now" card, one main button, Reject / Close in the dots menu and in the dialog. **Refund:** the why box only when the total differs.
- Purchase returns (supplier) looked at 360 / 1366: already in the purchase-form design, left as they are.
- Checks: full unit suite 9224 passed, 2 failed (`test_spa_shell` expected the old hx-sync, corrected; `test_page_html::test_hostile_input_is_fast[inline]` is a timing test, failed while e2e ran beside it), both rerun after. e2e returns (4) + spa_nav returns (1) passed after the last change; the whole mobile_layout + spa_nav ran before the review fixes (79 passed, 1 outdated test corrected). Screens 360 / 390 / 768 / 1024 / 1366 / 1920 + dark at 390. Reviewer: 3 minor, fixed.
- **List** (2027-01-01, owner: "like the orders list"): `returns/list.html` uses the orders list's markup (`s-ptable o-table`, `orders.css`): date block, customer, channel badge, All / Online / Counter (`?ch=`), search also by name, email, phone, reason with icon, amber row when a return waits for approval. Old misaligned desktop header gone. Checks after it: test_returns_pages, test_returns_create, test_spa_shell 88 passed; 5 return e2e passed; 360 to 1920 + dark 390 looked at. Full suite not rerun after this part.
- **Orders list:** a sale waiting for PayPal no longer has a button line of its own; its status pill is the button (`.o-ppopen` over the status cell), rows keep one height at 360 to 1920. 146 related unit tests passed.
- **Money pages** (2027-01-01): `/portal/payments/review/` opens the money page in the dialog after the password; the money page is redesigned (what the money still needs in one line, folded forms, PayPal history). `apps/portal/payments/present.py` (`next_step`, `manual_limits`); display only, the services still check every amount.

## 2027-01-01 home PC: portal and shop are two separate sites, plan-028 Release 1 BUILT (COMMITTED)
- Owner: no linkup at all between portal and storefront, portal logout -> portal login, portal will live on `portal.`. Built stricter than the plan: see "As built" in `docs/plan-028/plan.md`, D0016 (Accepted), runbook `docs/ops/domains.md`.
- **New local addresses:** shop `http://localhost:8000`, portal `http://portal.localhost:8000` (`localhost:8000/portal/` is a 404 now). `PORTAL_URL=` empty in `.env` = one address again.
- Code: `apps/core/hosts.py`, `host_paths.py`, `views/errors.py`, `apps/accounts/host_rules.py`, `host_middleware.py`, `adapters.py`; tests `tests/hosts/`, `tests/e2e/test_two_hosts_ui.py` (needs `E2E_PORTAL_URL`).
- Two independent reviews (security, adversarial): no way in on the wrong site, no money path; all findings fixed. Full unit suite 9480 passed.
- **Domain (2027-01-01):** GoDaddy, nameservers now GoDaddy's own (ns81 / ns82.domaincontrol.com; before: matt / fatima.ns.cloudflare.com). `@` and `www` -> the OLD site's hosting `169.58.200.166` (kept running), `portal` -> our VPS. The shop switches when the owner sets `@` to `173.249.14.4`; back = the old IP. Cloudflare may be added later (then trusted proxies for the client IP + SSL Full strict).
- Open: go-live (WP6, with the domain), WP7 (make `PORTAL_URL` required), landing by privilege (with plan-027). The VPS preview on the bare IP stays on one address until the domain is live.

## 2027-01-01 home PC: Google login keys set, user icon for staff (COMMITTED)
- The owner put the Google keys in this PC's `.env`: Google accepts the id + secret and both callbacks (`localhost:8000`, `nrgiftshop.it`; `www` is not registered). A real Gmail login is still to be done by the owner. Before launch: Publish app, keys on the VPS.
- The shop's user icon no longer throws a staff login into the portal: `/it/accedi/` shows `account/staff_here.html` (log out and log in as a customer / open the portal).
- Checks: storefront + accounts unit tests 1150 passed; walked in a browser at 1366 and 360 px.

## 2027-01-01 home PC: product cards and occasion tiles restyled (COMMITTED, latest)
Owner asked: make the cards more gorgeous. Display only.
- `product_card.html` in shop mode is `.pc-shop` (end of `cards.css`): framed, lifts under the mouse, serif name, gold button with a bag icon that turns red, second photo on hover (`ShopCard.hover_image`, not loaded on touch screens), a Details button when sold out. Portal cards are byte-identical. Occasion tiles: end of `pages.css`.
- Checks: unit storefront + catalogue + marketing + content + portal 4385 passed (1 timing test under load); e2e cards / shop / cart / offers 138 passed, return requests 7 after seeding; home + mobile_layout + pages 80 passed again with the final footer. Header 961-1060 px: smaller gaps, the bag icon was off screen.

## 2027-01-01 home PC: storefront Home upgraded, same design language (COMMITTED)
Owner asked: check the home page, make it a standard modern one, keep the design pattern. No migration, no setting.
- Order: hero, why buy here (`home/_trust.html`, facts from the settings), categories, Novità, promos, occasions + gift finder (for whom / budget, links to the shop's own `per` and `price` filters), Most loved, the shop card (`home/_shop.html`). Styles at the end of `pages.css`.
- Phones: product rows slide sideways (page 7865 -> 4818 px at 360). Tablets: full rows only, promos side by side.
- Novità: sold-out products last. `selectors/home.py` `budgets` / `recipients` (+2 queries), `price_bucket_counts` shared with the shop filters. Italian headline corrected: "scelto a Firenze".
- Not built, needs the owner: `.x/.ai-suggest-me/2027-01-01-home-page-gaps.md`.
- Checks: storefront + content + marketing unit tests 1698 passed, 3 timing tests (`test_hostile_input_is_fast`) failed under load and passed alone; e2e: new `test_home_ui.py` 9, mobile_layout + storefront + banner + offer + cart + pages 115 passed; ruff, mypy, import contracts clean; looked at 360 to 2560 px.

## 2027-01-01 home PC: storefront footer redesigned (COMMITTED)
Owner asked: footer modern and user friendly. No migration, no setting.
- `templates/storefront/partials/footer.html`, all its styles now in `static/storefront/css/footer.css` (old rules removed from style.css / utilities.css). Quick buttons (WhatsApp, Call, Write, Track order), social icons, address opens Maps; last row is one slim line: legal pages, ©, PayPal mark, back to top (owner: no language switch there); phones: accordions in one card. Still compact (owner 2026-12-14). Empty shop settings hide their part.
- `sf.paypal_open`: the footer names PayPal only when checkout is open and PayPal can take money.
- Home product grid: 3 columns at 641-720 px (4 caused a sideways scroll).
- Checks: storefront + accounts + architecture unit tests 1159 (one narrowed after, its file passed); content 1638-run timing tests pass alone; storefront e2e 146 passed + 4 order-page tests after resetting used-up seed data; ruff, mypy, import contracts clean; seen at 360 to 2560 px.

## 2027-01-01 home PC: charts and short reports on the portal Home (COMMITTED)
Owner asked: analytics, graphs and more reports on `/portal/`, modern, interactive, right on every screen. No migration, no new setting, no library.
- **Code:** `apps/portal/dashboard/` (`period.py` what is asked and compared, `build.py` the figures, `views.py` the Excel file `/portal/insights.xlsx`), reads in `apps/orders/insight_selectors.py` (staff-safe), `owner_selectors.profit_by_bucket / profit_by_product / refunded_for_returns` (owner only), `apps/stock/selectors/insights.py`. Templates `templates/portal/dashboard/`, `static/portal/css/dashboard.css`, `static/portal/js/dashboard.js` (own SVG chart, CSP-safe).
- **Page:** work cards, then a period (7 / 30 / 90 days, this month, 12 months, own dates) and channel filter that swaps only `#insights`; 5 key figures against the period before; line chart (Sales / Orders / Profit) with tooltip, arrow keys and table; online / counter; what became of the orders; best products; categories; weekday by hour; money received by method (owner: by person); returns; then right now: dues by age, stock health, not sold for 60 days.
- **Rules:** a sale in the charts is a delivered order, before returns (a past month never changes); profit is after returns, on the day a return finished. The "Today's sales" card still leaves out an order returned in full. While the period ends today it is compared up to the same time of day. Staff never get profit, cost, refund sums or money per person.
- Portal is English only (D0012): no Italian texts added.
- Checks: full unit suite 9193 passed, 1 skipped, 2 failed (`test_page_html::test_hostile_input_is_fast`, timing tests under load; the file passed alone after, 151 passed); e2e dashboard + spa_nav + mobile_layout + orders 86 passed; ruff, mypy (254), import contracts clean; independent review done (10 findings, 9 fixed, 1 accepted: staff see the net money received, as on the order page).

## 2027-01-01 home PC: walked the storefront as a customer, every issue fixed (COMMITTED, latest)
Owner asked: use the real pages as a customer with test data, try every transaction, check cookies / EU rules, fix what is wrong. Google and PayPal were pretend servers (real PayPal popup log in still untested). No migration.
- **Needs `uv sync` on every PC / an image rebuild on deploy:** `django-allauth[mfa,socialaccount]` (PyJWT was missing: every Google log in ended in a 500).
- Orders: portal keeps its next-step button for a shipped Standard order with a typed tracking number; an unpaid order page has "Pay now" back to the payment; an expired order says so; an order page without access shows the "new link" form (still 404, same for unknown numbers); done page main button = follow the order; delivery cards say Free when this cart ships free; sold-out line is named and links to the cart.
- EU: button "Order with obligation to pay"; `order_placed` / `order_confirmed` mails carry prices, payment, delivery, 14-day right (+ the longer shop window), seller, terms (`emails._summary`, `templates/emails/_order_summary.*`, redacted after 7 days); returns / not returnable shown at checkout and on the product; a full change-of-mind return within 14 days also suggests the standard delivery fee (`_delivery_fee_due`); return window setting min 14.
- Small: log in button after a password reset, Italian accents in account mails, page title "Cassa".
- Checks: unit 9148 passed, 1 skipped; storefront + orders e2e 166 passed, 5 skipped; ruff, mypy, lint-imports clean; independent review done.
- Open for the owner / adviser: `.x/.ai-suggest-me/2027-01-01-eu-rules-open-points.md` (guest withdrawal form, 30-day lowest price, GPSR producer data, legal pages, shop data). Known limits from the review: a guest's notice by mail has no date field, so a return typed by staff after day 14 suggests no delivery fee; the Express cap uses today's standard fee.

## 2027-01-01 home PC: Damaged stock list + Repair / Write off in the dialog (COMMITTED)
- `/portal/damaged/`: soft green Repair and red Write off buttons, source pill, own At risk column, row opens the stock card. Both actions open in `#pe-modal` (`damaged/_action_modal.html`, shared `_fields.html`; `action.html` stays the full page): stepper, live value, ready reasons (`stock.js` `data-da`). After a save the same search / page is kept (`dialogs.page_behind`). Mark damaged is still a page.
- Checks: `tests/e2e/test_stock_ui.py` 121 passed, `test_damaged_pages.py` 38 passed, ruff / mypy / lint-imports clean.

## 2027-01-01 home PC: storefront checked and fixed, customer returns (COMMITTED + PUSHED)
Owner asked (going to sleep): check the whole storefront, fix design and development gaps, full testing. No migration, no new setting.
- **plan-012 slice B built:** the customer asks for a return from My orders (`services/returns_customer.py`, `views/account_returns.py`, `forms_returns.py`, IT `/ordine/<n>/reso/`), sees its state on the order page, gets a mail; staff handle it in the portal like any other.
- **Checkout:** a phone number is required for a delivery (own, recipient's or the saved address's), two columns on desktop, `*` marks.
- **Fixed:** Add button on the wishlist page, language switch losing the shop filters, silent cart errors, a proper page for an expired form (`403_csrf.html`), return days read from the settings, coupon banner without a cart, Track order in the footer, "due" on My orders, phone header, gift picture for products without a photo, order / cart / account pages in two columns.
- **Reviews:** reviewer (0 blockers, 4 should fix, 5 nits) + security-auditor (1 low): all fixed, tests added.
- **Checks:** full unit suite 9292 passed, 17 failed; the 17 (15 missing Italian texts, 1 CSS place, 1 over-wide assertion) corrected and their files passed after; the whole suite was not run again. Full e2e: 638 passed, 6 failed, 17 skipped; the 6 (login test hitting the wishlist sync limit) and all skips passed in a rerun of 5 files (86 passed, 0 skipped). ruff, format, mypy (253), import contracts (7), makemigrations clean. Storefront pages at 360 / 390 / 768 / 1280 / 1920: no overflow, no console errors.
- **After that:** product cards keep prices in one line; a product with sizes has a "Choose" button (`pc-pick`). Checked: storefront + catalogue unit tests 1109 (one outdated test corrected), storefront + layout e2e 103 passed.
- **e2e seeds:** `tests/e2e/return_request_seed.py`, `tests/e2e/variant_seed.py` (not in nightly.yml yet: there those tests skip).
- **Left:** `.x/.ai-suggest-me/2027-01-01-storefront-audit-left.md`; cart / checkout / accounts stay closed in production until the PayPal proofs.
**Next:** owner looks at the new pages; release items wait for the owner.

## 2026-12-31 office PC: portal UI polish by the owner's requests (COMMITTED + PUSHED)
The owner accepted UI polish after the code freeze. No migration, no new setting.
**Done (commits on top of `a1d81e5`):**
- `ef0f8a0` offer detail fits 360 to 1920 px (24", 16", 14" screens).
- `88bcc46` coupon detail + editor in the offer look; smaller Active / Inactive segments, rounded Generate; the password (reauthenticate) step opens in `#pe-modal`.
- `45283bf` fix: coupon editor CSS (`.cp-cform` scope) hid Save in the banner and pages editors.
- `669a573` banner editor in the offer look; banner list fits phones (`tests/e2e/test_banner_ui.py`).
- `5c93886` offer + coupon lists: time chips ("5h 20m left", `marketing/texts.py:short_span`), banner thumb, sold %, Copy code (portal.js `data-copy`), hot bars. Tests `apps/portal/tests/test_marketing_list_chips.py`.
- `d036da3` Change password and the reset link open in the dialog (`apps/portal/account_password.py`, `partials/_password_change.html`, `_password_reset.html`; portal.js arms `a[data-pe-ensure]` only on the `data-shell="portal"` body, so plain-shell money pages keep no hx- attributes). Reset always uses the signed-in user's email. Tests `apps/portal/tests/test_password_change_dialog.py`.
- `29f9522` customer page `/portal/customers/<id>/`: avatar header, Orders / Paid / Open tiles, Contact (Call, WhatsApp), Level (Verified since, Mark / Remove Verified), Verified history timeline, orders table full width. Only `customers/detail.html` + `customers.css`.
- Answered (no code): About / Contact need no banner (About has `lead_image`). Idempotency: PayPal-Request-Id on create / capture, refund request_id + custom_id, unique webhook event_id, DB uniques, checkout_key, entry_key; open: A8 1 h window only seen within seconds in sandbox, no real sandbox capture yet, POS not checked. Customer edit: none by design (plan-008 Q8, owner: staff read-only, only the owner changes Verified); owner-only phone / note / disable could be a later plan, not before release.

**Checks (real):** unit full suite 9026 passed after `d036da3` (`test_offer_races.py` flaked once under `-n auto`, passed alone and later); customer pages 22 passed. ruff, mypy (252 files), lint-imports clean at `5c93886` / `d036da3`. e2e on 8010 (`-m mobile`): lists 114 passed; password dialog shell + spa + layout 102 passed; customer page customers_activity_ui + mobile_layout + spa_nav 80 passed. Browser 1920 / 1366 / 1024 / 768 / 390 / 360: no horizontal scroll, no console errors, taps >= 44 px on touch. NOT seen: a customer with no phone, an inactive customer. Full unit suite not run after `29f9522` (template + CSS only).

**Next steps:** unchanged from the home PC section below: office DB `export_release_copy`, owner checks the list, TEST product 200 (owner's OK), go/no-go, owner questions (DNS, Gmail app password, backup OAuth, Sentry, withdrawal button, `docs/user pass.txt` out of the repo, RT, POS printer).

## 2026-12-31 home PC: storefront release prep while the owner slept (COMMITTED + PUSHED)
**Done (on top of `f21f919`):**
- **SEO:** `/sitemap.xml`, canonical, hreflang, link previews, JSON-LD, favicon (`apps/storefront/seo.py`, `selectors/sitemap.py`, `views/seo.py`, `urls_root.py`, `{% block seo %}` in the storefront base, empty in `404.html`). Every address is built on `SITE_URL`, so it must be right in production.
- **Cookie box removed** (D0014: technical cookies only). Phone footer links 44 px, headings h2. New text gold `--gold-t: #856621` in `static/storefront/css/style.css` (one line to change if the owner dislikes it).
- **Legal drafts** IT + EN in `apps/content/starters/` (privacy, cookie, terms, returns, shipping), notes for the adviser in `docs/legal/adviser-notes.md`. Nothing is published.
- **C5 copy:** `export_release_copy` / `import_release_copy` (`apps/portal/release/`), steps in `docs/ops/deploy.md`. Refuses a database that is not fresh and settings typed on the server (`--replace-settings` overrides). Never run on real data yet, nor in the Linux container.
- reviewer + security-auditor ran on the diff: no critical; findings fixed (settings overwrite, extra files, half-written pictures, 404 tags, hreflang, privacy text).

**Checks:** ruff, format, mypy (252 files), import contracts (7), makemigrations clean. Full unit suite: 9182 passed, 2 failed, 652 skipped; the 2 (`test_hreflang_tags_for_both_languages`) expected the old Host-based address, were corrected, and `apps/storefront apps/core apps/content` + the copy tests were run again after that (the whole suite was not). Storefront e2e (12 files): 190 passed, 1 failed (old heading text in `test_pages_ui.py`, corrected); after the review fixes storefront + mobile_layout + pages again: 79 passed, 12 skipped (the seed has no product with two variants). Lighthouse mobile, dev server: home 93 / 98 / 100 / 100, shop 97 / 98 / 100 / 100, product 88 / 98 / 100 / 100 (performance / accessibility / best practices / SEO). NOT run: portal e2e, the import inside the Linux container.

**Open for the owner:**
1. Release date: still 1 January, or 2 / 4 January?
2. **Product list for the copy:** in the home DB 52 of 56 products are demo, so the default copy brings 4 and leaves 7 categories empty. The office DB is the source (Q3) and was not looked at.
3. Law, before online orders open: withdrawal button and standard-shipping refund (`.x/.ai-suggest-me/2026-12-31-withdrawal-button-and-shipping-refund.md`).
4. Company data, legal check, DNS (Cloudflare), Gmail app password, backup OAuth, Sentry / UptimeRobot.

**Next steps:** office PC: pull, `export_release_copy`, owner checks the list -> server: fresh DB, `--dry-run`, import -> company data -> go/no-go.

## 2026-12-30 office PC: release prep C2, C4, C6, C1 + nightly (COMMITTED + PUSHED)
**Current goal:** plan-015 release 1 (Fri 2027-01-01). Code freeze passed Wed 30 18:00: from now on only fixes for a red check. Next: Thu 31 C5 data copy + go/no-go 18:00.

**Done (all on `main`, pushed):**
- `cfeffeb`, `6e220fd`, `3eb2719` **C2 CI green** (GitHub run for `bfe427f`: checks, docker, backup-restore all success; e2e job runs on PRs only). Causes found: deploy check lacked `PICKUP_PIN_KEY`; Caddyfile check lacked `app.caddy` (now also validates `Caddyfile.edge`); backup-restore migrate lacked 4 env keys; **the backup image had no `python3`** (backup.sh / restore.sh parse DATABASE_URL with it: every backup and restore would have failed on a server too; added + build smoke test); **PostgreSQL 17 `pg_restore` needs `--dbname`** (restore.sh); tests too slow one after another (~24 min > 20 min limit) -> `pytest-xdist` dev dep, CI `pytest -n auto`, job limit 30 min; `page_html._join_text` (200 000 stray `<` 0.82 s -> 0.23 s, fixes `test_hostile_input_is_fast[lt]`); `test_lint_imports_passes` reads UTF-8 (Windows cp1252 flake); tick lock test unlocks explicitly (`fb91390`, CI flake).
- **C4** `.env.example`: 15 key names appended (no values) by the owner's request, without reading the file (deny rule). `test_env_example_lists_every_settings_key` passes.
- `5007cc8` **C6** `apps/core/robots.py`: `/robots.txt` (Disallow portal, accounts, payments, fulfilment, i18n + IT/EN cart, checkout, order, login, account, wishlist, search suggest; never the admin URL) + `RobotsTagMiddleware` (`X-Robots-Tag: noindex, nofollow` on every private path incl. admin + /healthz, unless the view set one). Guard test `apps/storefront/tests/test_robots.py`: a new storefront URL must be in PUBLIC or private.
- `7410ca7` **C1** `MenuItem.built` (= has a path): sidebar, bottom bar and "+" sheet hide Reviews, AI chat bot and the 7 plan-014 reports; the "coming soon" URL still answers. Tests in `apps/portal/tests/test_portal.py`.
- `39c03f3`, `d9b4b94`, `bfe427f` **Nightly** (was red every night since 12-27, 334 seed errors): e2e settings tracked as `config/settings/e2e.py` (dev + DB `nrgift_e2e_run` + fake PayPal); seeds use `config.settings.e2e`, PYTHONPATH = repo root; nightly + PR e2e jobs use it and DB `nrgift_e2e_run`; nightly limit 45 min (full e2e ~30 min); returns tests skip the channel pill (`.p-pill:not(.o-chan)`); `CHECK_JS` waits (2 s max) for finite animations before measuring (toast Close read 43 px at scale .98). `.x/.tmp/e2e_settings.py` is now a shim importing `config.settings.e2e`.
- **gh CLI**: portable `.x/.tmp/gh/dist/bin/gh.exe` (git-ignored), signed in as the owner on THIS PC only. Read CI: `gh run list`, `gh run view <id> --log-failed`; start nightly: `gh workflow run nightly.yml --ref main`.

**How to verify (last real results, 2026-12-30):** GitHub CI run for `bfe427f`: checks / docker / backup-restore success. Local full unit suite `TEST_DB_NAME=test_nrgift_ci uv run pytest -n 6 -p no:randomly -q`: 9124 passed, 652 skipped, 0 failed (after C1). ruff, format, mypy (243 files), lint-imports (7 kept) clean. e2e on 8010 (`DJANGO_SETTINGS_MODULE=config.settings.e2e`, `-m mobile`): mobile_layout + spa_nav 76 passed; purchase_returns + mobile_layout 97 passed; counter_paypal + paypal + offer/coupon storefront 92 passed. Nightly on GitHub: run for `d9b4b94` 577 passed, 3 failed (2 = toast 43 px, fixed in `bfe427f`); the manual run 52746217687 on `bfe427f` was still running at checkpoint time: check it with `gh run view 52746217687`. NOT done: Lighthouse locally, screenshots of the hidden menu.

**Open (known):** `tests/e2e/test_supplier_pay_ui.py::test_back_arrow_goes_to_the_page_it_came_from[1280]` fails once a night on CI (purchase save stays on `/portal/purchases/new/?supplier=N`), 1 in 6 locally, not reproduced since; its assertion now prints the form's errors/toasts. Read them in the next nightly.

**Next steps:**
1. `gh run view 52746217687` (nightly on `bfe427f`): if red, read `--log-failed` and fix (fixes for red checks are allowed after the freeze).
2. Thu 31: **C5 data copy script** (plan-015 §3 C5 / §4: keep primary keys, skip migration-seeded rows, user FKs -> new owner, checks of §4, unit test on an empty DB). Before the copy: ask the owner, then delete TEST product 200 from the office dev DB.
3. Go/no-go Thu 31 18:00 (plan-015 §5).

**Open questions for the owner:** DNS (`nrgiftshop.it` -> Cloudflare, `www` -> 169.58.200.166; both must point to the VPS 173.249.14.4); plan-015 §9: company data, legal texts, which DB is the data source (office or home PC), backup Google Drive OAuth; `docs/user pass.txt` out of the repo; RT status for the till ticket; the real POS printer test. Freeze time zone was taken as the owner's local time (Bangladesh).


## 2026-12-30 home PC: offer pages redesign (COMMITTED + PUSHED)
**Current goal:** portal polish, page by page, as the owner asks. No plan is in progress. Release plan-015: freeze Wed 30 18:00, go/no-go Thu 31 18:00, release Fri 2027-01-01.

**Done:**
- `/portal/offers/<id>/`: time bar, totals with a sold / reserved / left bar (`offers/_split.html`, SVG), all products in one compact "Products" card (photo, English names, variants under the name), side column. `offer_selectors.DetailLine` has `product_name_en`, `variant_label_en`, `thumb_url`.
- New, Edit and Duplicate are PAGES in the detail page's look (`form.html`, `_line_block.html`); only the PASSWORD opens in `#pe-modal` (owner's correction: never put the whole form in the dialog). End now and Delete stay in the dialog (`_confirm_modal.html`).
- How: `password_first(resume=...)` (`_page_form` in `apps/portal/password_step.py`) + `partials/_gate_link.html` on the links. Save after the 5 minutes: the page stays, the password is asked in the dialog, then `peGateOpen` (catalogue.js) sends the form again with a new `issued`. nav.js lets a boosted answer with HX-Retarget through.
- Known: a typed address, F5 or browser Back on the form after the 5 minutes still shows allauth's own password page.
- No migration, no new setting.

**Checks:** ruff, format, mypy, import contracts, makemigrations clean. Full unit suite 9095 passed + the 2 known failures (`test_env_example_lists_every_settings_key`, `test_hostile_input_is_fast[lt]`). e2e (offer portal + storefront, product editor, orders, users, spa_nav, portal shell; `-m mobile`): 91 passed, 1 failed; that one was a wait in `test_orders_ui.py` that matched hidden text, fixed, and the orders file then passed 3 times in a row (7/7). A second flaky wait there (string `wait_for_function` blocked by the CSP) was fixed too. NOT run: Lighthouse. NOT seen: an offer with a banner image.

**Next steps:**
1. Ask the owner which page to redesign next (or fixes on the offer pages).
2. plan-015 go-live, offered and NOT answered: CI is red (C2), `robots.txt` (C6), hide unbuilt menu items (C1), data-copy script (C5), legal drafts (L1). DNS seen 2026-12-29: `nrgiftshop.it` points to Cloudflare and `www` to 169.58.200.166, not to the VPS 173.249.14.4.
3. The open steps and questions of the 2026-12-29 section below (POS printer test, RT, TEST product 200).

## 2026-12-29 office PC: counter sale on one page, till ticket, Settings + Help (COMMITTED + PUSHED)
**Current goal:** portal polish before the plan-015 release (code freeze Wed 30 18:00, go/no-go Thu 31 18:00). No plan is in progress; the next plan work waits for the owner's word.

**Done this session (all on `main`, pushed):**
- `fe8eb79` Settings + Users pages redesigned; Shipping layout (Pickup under Standard, Express on the right from 1200 px); **Help guide** button before History on Settings > Shipping and Payments: a dialog in EN | BN | IT (hardcoded templates `templates/portal/settings/help/{shipping,payments}_{en,bn,it}.html`, switch remembered in localStorage `nr.help.lang`; drift test checks every field label is named in every language).
- `cbdc900` Counter sale (`/portal/counter-sale/`):
  - photos before the name in search chips and ticket lines (`CounterVariant.thumb`, `TicketLine.thumb_url`; variant photo, else product photo, else gift icon);
  - "Customer (optional)" folded (`_contact.html`, open only when something is typed);
  - Customer and discount in the dialog (`_extras_modal.html`, `counter_extras`, `counter_extras_link` with `password_first`);
  - **PayPal QR and "Sale done" open in the counter page's dialog**: a boosted Complete sale redirects to `counter-sale/?paypal=<n>` / `?done=<n>[&replay=1]`, a hidden `hx-trigger="load"` loader opens `…/paypal/<n>/?modal=1` or `…/done/<n>/?modal=1` and `hx-replace-url` cleans the address. PayPal views answer in the dialog when `?modal=1` (`views_counter_paypal._context` adds `?modal=1` to every form URL; 400 becomes 422 in the dialog; paid/switch -> `go_to(done_url(...))`). `_paypal_modal.html` has `data-pe-refresh` (closing reloads the counter page). Old full pages stay for direct links / no JS. Order list/page "Open the PayPal page" -> `present.paypal_open_url`. No money rule changed (D0006 gate untouched).
  - **80 mm till ticket** (owner): `apps/portal/orders/ticket.py` (TEXTS/METHODS in IT + EN hardcoded, `ticket_data`, `ticket_report`, `pdf_height_mm`), views `order_ticket` (viewer `ticket_viewer.html` with Italiano | English), `order_ticket_doc` (`reports/docs/ticket.html`, logo, `static/portal/css/ticket.css`), `order_ticket_pdf` (one page 80 mm x counted height). Ticket button beside Receipt on the order page and Sale done; the language picked under Sale done (`_ticket_print.html`, `print.js`, localStorage `nr.ticket.lang`) goes into every ticket link. Report modal hides Excel when `data-xlsx` is empty. Says "Documento non fiscale".
  - Order page "Counter sale" pill: the button is a 44 px tap target, the pill inside keeps its look (fixed 6 failing mobile-layout e2e).

**How to verify (last real results, 2026-12-29 office PC):** ruff + format + mypy clean; `uv run --with pytest-xdist pytest apps/portal apps/orders -n 6 -p no:randomly -q` 4710 passed, 1 skipped; full unit suite (before the ticket work) 9080 passed + the 2 known failures; e2e on 8010 with `-m mobile`: `test_mobile_layout.py` + `test_reports_ui.py` 76 passed, `test_counter_paypal_ui.py` + `test_orders_ui.py` 26 passed. Browser on localhost:8000 (360/390/1280): counter dialogs, ticket viewer + modal, PDF rendered with WeasyPrint (80 x 122 mm, one page). NOT done: a print on a real POS printer; Lighthouse.

**Next steps:**
1. Owner prints a ticket on the real POS printer (PC USB driver: paper 80 mm, margins None; phone: a print service app such as RawBT, or the PDF). Adjust size / font if asked.
2. plan-015 go-live tasks (C2 CI, C6 robots/noindex, C4 .env.example, C5 data copy, C1 hide placeholder menu items, L1 legal drafts, DNS) when the owner says.
3. Delete TEST product 200 before the release data copy.

**Open questions for the owner:**
- Does the shop have an RT (registratore telematico)? If yes the ticket is only an extra paper; the fiscal document comes from the RT. Owner will find out and tell.
- Unanswered offers: variant stock pill in the product editor; group the counter search by product; Help guide for Shop info and Users; read-only roles page before plan-027.
- `docs/user pass.txt` (untracked, never read, never committed): move it out of the repo or git-ignore it.
- PayPal on this office PC: no PayPal keys in `.env`, so `paypal_ready()` is False and the counter shows no PayPal QR here (home PC has sandbox keys).
## 2026-12-28 home PC (late night): plan-029 B, C, D built
- Owner: "b,c,d banaw", everything on `main` (no other branches, see `.x/.memory/feedback-one-branch.md`).
- **B** Reports > Stock ledger (owner + staff): `stock/selectors/stock_ledger.py`, `portal/stock/{stock_ledger_report,views_stock_ledger}.py`. **C** Reports > Price changes (owner): `catalogue/price_history.py`, `portal/catalogue/{price_report,views/price_report}.py`. **D** last change line + dialog in the product editor. No migration. Not deployed.
- Reviewed (3 minors fixed) and security audited (nothing found). e2e: `test_stock_ledger_ui.py` 8/8, reports 12/12, product editor 6/6. Lighthouse not run on the new pages.
- **Redesign** of both report pages, their PDF and every Excel export (owner: more modern): `static/portal/reports-data.css`, `portal/reports/_data_*.html`, `.r-data` in `report-doc.css`, `core/xlsx_export.py` (`Head`, `Col.tone`). See the plan's Build notes.
- Checks: full suite 9020 passed, 3 failed: 2 known + `test_pages_have_no_invalid` (fixed; the 3563 related tests rerun: only the known timing failure). Committed and pushed.
- **Product edit page made shorter (owner):** section chips removed (template + `catalogue.js`), offer note = one thin pill, Price & variants card without help text: 4 fields a row, options on one line, variants as a tight list. Photos: one row that scrolls sideways (same photo size), tools on the photo, "Add photo" in the heading. Details: Category beside Short text from 1024 px. Back button = the shared `p-back`. Option dialog: ONE template `panels/_option_dialog.html` for add and edit (tiles, chips, IT / EN rows, one Save -> `op=save` -> `options.save_option`, all or nothing; used values show a lock; `option_presets.py`). The old single ops (rename, rename_value, add_value, move_value, value delete) have no UI any more: remove later. Before the commit: full unit run + e2e. e2e editor 6/6, ledger 8/8, catalogue forms 8/8. Variant dialog (new + edit) redesigned in the same style: `_variant_modal.html` + `_variant_field.html`, value chips with colour dots, `data-taken` dims existing combinations, a new variant starts on the first free one (`VariantForm.free_values`), shop switch. Option dialog brought to the same field size (42 px / 15 px desktop, 48 / 16 phone), IT / EN tags, value count, colour dots. "Delete variant" sits in the edit-variant dialog (owner only, not for the last variant; a refusal shows there); a tap on a lock says why the value stays. History, Price changes and Delete of the editor menu open in `#pe-modal` (`?modal=1`): `portal/catalogue/history.py` (entries), `_timeline.html`, `_history_body.html`, `_history_modal.html`, `_prices_modal.html`, `_delete_modal.html`; filter `?kind=` (`selectors.HISTORY_KINDS`); direct URLs stay as pages with the same content. Order page: "Edit details" opens in the same dialog (`orders/_details_modal.html`, `portal/dialogs.py` in_modal + go_to, shared `partials/_dialog.html`, `_dialog_head.html`, `css/dialog.css`). Order page: counter-sale note = tooltip on the pill (`data-o-tip`, portal.js, closed state in localStorage); Details card: Call / WhatsApp / Map / Email / Edit are icons in the heading (`.o-icos`). The order header and Edit details show the channel as icon + text (`.o-chan`, same colours as the list). Committed 2026-12-29.
- **2026-12-29 (same design batch, committed):** the order page's Owner section opens in the dialog: money panel (`payments/_order_modal.html`, shared `_panel.html`), owner actions (`orders/_owner_action_modal.html`), sorry coupon (`coupons/_sorry_modal.html`); also cancel / refuse / approve of a paid order. The password comes in the dialog: `apps/portal/password_step.py` (`password_first`, replaces `reauthentication_required` on these three views; full pages unchanged; a POST after the password ran out is dropped, not replayed). Motion in `static/portal/css/dialog.css`. Tests: `test_owner_dialogs.py`, `test_orders_ui.py`. Security review: no gate bypass; one low finding fixed (a password sent without htmx is not kept in the session). Code review fixed: a refused option Save no longer drops a colleague's new value, names can be swapped, `nav.js` merges the head for HX-Location pages, late answers do not reopen `#pe-modal`, error banner on every dialog link. Open: `.x/.ai-suggest-me/2026-12-29-option-dialog-followups.md`. Full unit suite: 9048 passed, 3 failed: the 2 known (`test_env_example_lists_every_settings_key`, `test_hostile_input_is_fast[lt]`) + `test_purchase_pages` history text (test corrected, file rerun). Browser: editor, orders, catalogue forms, ledger, counter PayPal, reports, SPA navigation, shell, supplier and stock files; Lighthouse not run.
- Next: nothing open in plan-029. Before plan-027 starts, refresh its baselines (routes, inventory, test count) in `docs/plan-027/gates.md`.

## 2026-12-28 home PC (night): plan-029 written, package A built
- Owner: price changes must show where they came from (product page or purchase number), and a stock ledger per product and range (opening, movements, balance) with filters by transaction, customer / supplier and type.
- `docs/plan-029/plan.md` v1.1 (adversarial review written in). **A built:** `PriceSource` in `catalogue/services/prices.py`, required on `set_variant_price`, `add_variant`, `update_variant`; `apply_sale_prices` takes the purchase id and number. Logged in `data["source"]`, shown in the product history and activity log. No migration.
- Next: B stock ledger, C price report, D editor line + dialog, after the release and the portal design, before plan-026 / plan-027; then refresh the plan-027 baselines. Short re-check of v1.1 before B.
- Checks: full suite 8911 passed, 12 failed; 10 of them only because this PC has `PAYPAL_MODE=sandbox` (they pass with it empty: always run the suite with `PAYPAL_MODE=` too), 2 known (`.env.example` keys, `test_hostile_input_is_fast[lt]` timing). ruff, mypy, lint-imports clean. e2e not run.

## 2026-12-28 office PC (evening): product editor + variants dialogs + English default (COMMITTED + PUSHED)
- **Product editor** `/portal/products/<id>/` (owner: "user friendly + modern"): one layout (Page/Form switch removed), header with Online/Offline switch + one Save, sticky section chips, cards, a save bar when something changed. Commit `9c3107b`.
- **Options & variants** (owner: "edit noton page ee na, modal ee"): option Edit / Add option / variant edit / add variant all open in `<dialog>`s (`?modal=1`, `views/parts.py _variant_saved`); "N combinations have no variant yet · Create N" note; rows with thumb, price, Default/Hidden, ⋯ menu. A product WITHOUT options: its Standard row still opens the full variant page (the product form's loaded_at stamp).
- **Languages** (owner, several turns): option + variant dialogs show IT and EN **side by side** (a switch there was tried and REMOVED on the owner's word); Add option has two lists, Values (IT) | Values (EN), paired by position (`Rosso=Red` still works); the **New variant** dialog has an IT | EN switch (opens on EN).
- **Portal default language = English** (owner "portal er default language english rakho", D0012): catalogue names show English, else Italian, via the `|en:"name"` filter (`apps/portal/templatetags/portal_tags.py`); product list cards `lang="en"` and name sort by `name_sort` (EN else IT); editor IT/EN tabs open on EN; activity labels + marketing product chips English. Storefront and the editor's customer preview card stay Italian. e2e helper `tests/e2e/editor.py italian_tab()` opens the IT tab before typing `#id_name_it`.
- Checks at the last commit: ruff / format / mypy / check clean; unit 8902 passed + the 2 known failures; e2e product editor + catalogue layout + catalogue forms + stock all passed.
- **Open:** TEST product 200 "TEST Tazza (prova varianti)" in the office dev DB (4 variants) must be deleted before the data copy for the release; generated variants get weight 0 (copy weight? not asked yet); dead old CSS (`.p-pdp`, `.p-edit-cols`, `.pe-variants .p-variant`) to clean after the freeze; `docs/user pass.txt` is untracked and NOT committed (owner to decide: move out of repo or .gitignore). Nothing here is deployed to the VPS.

## 2026-12-28 office PC (later): plan-028 Portal / storefront hosts PLANNED and REVIEWED (not built, not committed)
- Owner: portal on `portal.nrgiftshop.it` (open it -> login -> dashboard / home / orders by privileges), shop on `nrgiftshop.it`, cookies apart; after the first release: IP + device restriction for the portal and a request checker for the storefront. "tomi ei planing golo likhe rakho".
- Files: `docs/plan-028/plan.md` **v1.1** (2 scouts, architect, adversarial review: 3 blockers + 11 majors + 11 minors written in), `docs/decisions/0016-*.md` (Proposed), ROADMAP + decisions README rows, status + tasks rows.
- Shape: ONE URL table + `HostGuardMiddleware` (not two URL modules: `reverse()` would break), `PORTAL_URL` empty = single host as today, account kind tied to the host, `__Host-sessionid`, pay links / QR always on the shop host. Later phases L1 IP, L2 devices, L3 storefront guard are sections in the plan.
- Next: the owner answers the 9 decisions (defaults are in the plan). Build after plan-027, switch on with plan-015, only on the owner's word.
- Same day earlier: demo data in the office dev DB (stock, coupons / offers, banners / pages): scripts in `.x/.tmp/demo_stock/`, notes in `.x/.memory/facts.md`.

## 2026-12-28 office PC: plan-027 G-pre DONE -> v1.5 (build-ready; waiting for the owner's word)
- Owner: "build start korar agee ki ki korte hobe sob complete kore ... plan update koro. testing lagle kore naw".
- G-pre (plan §13, `docs/plan-027/gates.md`):
  - three scouts plus the main session checked the plan against the code at `b0eb691`;
  - capabilities.md: 9 references fixed; the §11 mypy command fixed (the curated list); WP4 owns `tests/e2e/ops_seed.py`;
  - new rule: wrappers check inside the function (allauth resume).
- Baselines:
  - unit 8905 passed / 1 skipped / 2 known failures; ruff, format, mypy (237), lint-imports 7/7, check and makemigrations all clean;
  - e2e: 63 failures fixed. Seeded the e2e customer and an order; 2 CSS fixes (report modal tools 44 px, activity-log links 44 px below 1024 px); 6 stale e2e tests updated. A full re-run follows.
- §14 pre-build checklist. Left for the owner: push, name the build PC, and the plan-028 docs of the other session (uncommitted) committed or set aside before the freeze.

## 2026-12-28 office PC: plan-027 -> v1.4 (owner's non-regression contract)
- Owner: "role priviliges dinamic korleo jeno bortoman role priviliges ee jamela na hoy ... harness chara sorasori conversion ee jawa jabe na. full testing chara agaba na."
- Added plan §1a, R1-R11:
  - G-pre: check the plan's unchecked claims against the code;
  - a full gate G0-G7 after every package (whole-project checks, full suite, harness, e2e, manual owner + staff smoke at 360 / 1280);
  - known failures frozen; stop rule, one commit per package on branch `plan-027`;
  - `docs/plan-027/gates.md` log; two-step rehearsed deploy; post-migrate deploy check.
- Also added AC17 (parity invariant) and a change log; D0015 got a line.
- No design change, so no new review was run. Not built. Not committed yet.

## 2026-12-28 home PC: plan-027 Dynamic roles PLANNED and REVIEWED (not built)
- Owner: "full plan ... sob jaigar porno talika ... architect plan ... adversarial review complete koro"; all defaults approved, no questions.
- Files (committed and pushed 2026-12-28): `docs/plan-027/plan.md` **v1.3**, `capabilities.md` (68 keys, Staff 24), `inventory.md` (692 prod + 482 test lines, generator `.x/.tmp/plan027/inventory.py`), `docs/decisions/0015-*.md`; ROADMAP + decisions README rows. Reviews, scout reports and the generator: `docs/plan-027/sources/`.
- Reviews: round 1 (adversarial 3 blockers + 7 majors; security 0 high) -> v1.1 -> round 2 (3 majors) -> v1.2 -> confirmation: **adversarial build-ready, security buildable** -> Minors folded into v1.3.
- Orchestrator choices: no git worktrees (`.env` is per checkout and never copied); WP2-5 one after another with the harness after each; the full leak matrix only with `PARITY=1`.
- Visible changes only in Phase 2: Staff lose personal-coupon search by code; only an owner adds / reactivates portal users and changes emails.
- Next: build only on the owner's word. The PayPal fixes are committed (`405589e`). First the office PC pushes and keeps off `apps/portal/**` / `templates/portal/**`, then Phase 0 on a clean commit.

## 2026-12-28 home PC, night: PayPal sandbox run (latest)
- Money paths pass against the real sandbox: `.x/.test/plan-006-sandbox-results.md` (table, open items). Popup login, real phone, 3DS and a real dispute are still open.
- **Committed and pushed 2026-12-28:** two fixes (cookie notice under the PayPal buttons; declined payments no longer counted as reconcile errors) + these notes. The VPS does not have them.
- Buyer login goes into `.x/.tmp/sandbox/buyer.txt` (git-ignored); it was empty during the run. The scripts and how to run them: `.x/.test/paypal-sandbox-tools/README.md`.

## 2026-12-27 office PC (evening): portal design pass, committed + pushed (latest)
Owner asked page by page ("ei design ta thik koro"); each change checked at 360/390/768/1280 (+1536/1920 where asked).
- **Purchase detail** `/portal/purchases/<id>/` and **purchase return detail**: `.s-pview-split` two columns from 1024 px
  (left: products + History under them; right: Payment/Credit + More actions, sticky). Phones: products, pay, actions,
  history. The old `.s-pview-foot` CSS is removed (no page used it).
- **Report modal** (`templates/portal/reports/_modal.html`, `static/portal/js/report-modal.js`, `css/reports.css`):
  slim one-line head on every width, tools are round icon buttons (names in aria-label/title). **Share**: fetches the
  PDF and opens the system share sheet (WhatsApp, imo, Gmail...) via `navigator.share({files})`; shown only where the
  browser can share files (https or localhost); a lost user gesture shows "Tap again to share". Not tested on a real
  phone yet (needs https: VPS). Orders / Tax Free / Ledger reports all use this modal.
- **Supplier page**: the Ledger button opens the ledger in the report modal (`report_link` in `views_suppliers.py`).
  A report icon on each supplier LIST row was tried and REMOVED at the owner's request.
- **Adjustments list**: rows as tall as stock rows (details + note inside `.s-ameta`, one cut line 768-1279).
- **Stock card** `/portal/stock/v/<id>/` redesign: product hero (photo, SKU pill, reorder, value, Adjust / Mark damaged),
  number tiles with icons (also on the adjust / damaged forms), lots with a date badge + `<meter>` bar, movements as a
  timeline (in green / out red / damaged amber), rate panel on the right from 1024 px; full width (no 1100 px cap),
  lots + movements side by side from 1600 px.
- **Transaction numbers** on lots and movements (owner: "hmmm koro"): `apps/stock/selectors/stock.py` `_lots` /
  `_moves` now return purchase_number, invoice_ref, order_number, purchase_return_id/number, customer_return_number
  (string F() lookups, no orders import; lint-imports 7 kept). Links: purchase, order, customer return; purchase
  return only for the owner (its page is owner-only). Fixed: sale moves showed the raw `sale_out` (label "Sale" added
  in `apps/portal/stock/texts.py`).
- **Adjust / Mark damaged forms**: shared `templates/portal/stock/_picked.html` (photo, Change, tiles); from 1024 px
  form left + product card right (sticky); mode cards with icon + hint ("minus" icon added).
- **This PC**: MSYS2 + Pango installed (owner OK) so WeasyPrint PDFs work locally (`docs/ops/pdf-windows.md`);
  `tests/integrations/test_pdf.py` 41 passed, none skipped. A second dev server was run on port 8020 (owner asked).
- Checks before the commit: ruff, format (1127), mypy 237, lint-imports 7 kept, `node --check`; unit 8712 passed,
  1 skipped, 2 failed = the known `test_env_example_lists_every_settings_key` + `test_hostile_input_is_fast[lt]`
  (timing flake under -n 6: the file passes alone, 151/151). e2e NOT run for this pass (report modal tests in
  `tests/e2e/test_reports_ui.py` may look for the old PDF/Excel/Print words; stock e2e had 1 old fail: damaged list
  `.s-summary`).
- New strings without Italian yet: "Share PDF", "Tap again to share", "Download PDF", "Download Excel", "Sale",
  "Details", "Set what is on the shelf", "Units came in", "Units went out" (run makemessages + translate).
- `.x/.memory/facts.md` got two 2026-12-27 bullets (demo suppliers/purchases/returns/coupons/offers in the office PC
  dev DB) from another session; committed as they were.
- Next: owner checks the pages; e2e for reports/stock; Italian strings; activity-log tap targets; plan-026 build when
  the owner says; VPS deploy only with the owner's OK.

## 2026-12-27 office PC (later): login 768 fix + plan-026 written (NOT committed yet)
- `git pull` was already up to date (HEAD e40840f); dev DB and e2e DB migrated (10 migrations from the home PC).
- **Login 768 fix** (owner approved): `static/portal/portal.css` compact login sizes now start at 1024 px + mouse.
  e2e test_mobile_layout: 62 passed, 2 failed = /portal/activity-log/ row links 18-20 px tall at 768 / 1280
  (not the login; see `.x/.ai-suggest-me/2026-12-27-activity-log-tap-targets.md`, waits for the owner).
- **plan-026 Visitor analytics** final v1.2 (owner: own system, drop Umami Q32, no cookie banner, defaults for
  Q1-Q7). Review 1 (architect) written in. Docs written: D0014, `docs/plan-026/{plan,lia,privacy-texts,client-summary-bn}.md`,
  BRD 00 Q32 + BRD 06 rows, ROADMAP row (plan-015 drops Umami), decisions README. Build NOT started (waits for the go).
- Next: owner says commit / build; activity-log tap targets (owner OK).

## 2026-12-27 home PC, first tab: plan-009 slice B Pages BUILT, committed + pushed 2026-12-27 (latest)
- Owner: "/portal/pages/ eita doro" (banners: the owner will check them later). Decisions (AskUserQuestion):
  toolbar rich-text editor; Terms / Privacy versions stored now (checkout, contact form, Google sign-up);
  live fields like `[pay_later_limit]` render from shop settings, the Seller box stays automatic.
- Plan: `docs/plan-009/pages.md` v1.1 + "Review of the built B1", "Review of the built B2 and fix round 2", "Build notes".
  The sanitiser is our own stdlib `html.parser` allowlist (`apps/content/page_html.py`); nh3 was NOT added.
- Files: list in `.x/.tmp/sliceb_files.txt` (scratch). Migration `content.0003_pages`: dev DB + e2e DB migrated, VPS not.
  Deploy order: migrate BEFORE the new code serves (storefront footer + checkout read `content_pageversion`).
- Checks (2026-12-27, main session): ruff, format (1119), mypy 237, lint-imports 7 kept, makemigrations clean,
  `node --check`, orders diff hash unchanged (`.x/.tmp/orders_before.sha`); unit content+core+accounts+storefront+portal
  3844 passed, 1 skipped, 1 known fail (`test_env_example_lists_every_settings_key`); e2e (port 8016) test_pages_ui 6,
  test_legal_reaccept_ui 1, test_page_html_browser 2, test_spa_nav 12 passed. UI 4 widths pass after 2 fixes (toolbar wrap >= 768; confirm Back `data-back-step` in the shared `static/portal/back.js`);
  Lighthouse terms Perf 99 / A11y 98, /portal/pages/ 89 / 100. test_offer_portal_ui 1 fail = `zz-autumn` not listed (not this slice).
- Dev DB leftover: user `zz-b2js-owner@example.invalid` inactive, unusable password (ActivityLog.actor PROTECT).
- Committed 2026-12-27 in two commits (plan-024 first, then slice B + notes; the IT `.po`/`.mo` with both tabs' strings
  are in the slice B commit) and pushed. Next: the owner checks `/portal/pages/` and the banners on the port-8000 server
  (restart it); VPS: deployed 2026-12-27 (`e40840f`, dev DB copy). The VPS pages cookie / returns / shipping / FAQ / corporate stay 404 until the owner publishes them.

## 2026-12-26 home PC, first tab: plan-009 slice A Home & banners BUILT, committed 2026-12-26 (not pushed)
- Owner: "/portal/banners/ ... eitar kaj doro"; decisions: layout as today (1 hero + 2 promos), start + optional end with
  fallback, banners only (Pages = slice B later), owner only; Q1-Q5 defaults (no re-auth, ...). Plan: docs/plan-009/plan.md
  (v1.1 amendments + Build notes at the end).
- New: `apps/content/{banner_models,banner_rules,presenter}.py`, `services/{_common,banners}.py`, migration
  `content/0002_banners` (dev DB + e2e DB migrated; VPS not), `apps/core/imaging.normalize_banner`, storefront
  `templates/storefront/home/{_hero,_promos,_promo}.html` + `static/storefront/css/banners.css`, portal
  `apps/portal/content/*`, `templates/portal/banners/*`, `static/portal/banners.{js,css}`, tests (content, core,
  storefront, portal, e2e `tests/e2e/{banner_seed,test_banner_ui}.py`).
- Edited: storefront home view/selector/template, `pages.css` (hero background moved to markup), portal urls/menu/
  activity labels (+ "Site content" area), `templates/portal/base.html` (ONE line `portal/banners.js`; the rest of
  that file's diff is the PayPal tab's), `tests/e2e/test_spa_nav.py` (products loads stock.css now), query budgets in
  `test_home.py` / `test_offers_cards.py`, `pyproject.toml` (mypy files), docs (ROADMAP row, data-model Banner row).
- Checks: ruff / format / mypy 228 / lint-imports / makemigrations clean; unit content+core+storefront+portal green
  (numbers in plan Build notes); e2e test_banner_ui 7/7 x4, test_spa_nav 12/12; test_offer_storefront_ui 3 fails =
  stale seed offer `zz-spring` now active (pre-existing e2e DB state). Lighthouse NOT run.
- Owner's port-8000 server: restart to see it. Committed 2026-12-26 (owner "commit koro") without the PayPal tab's
  work: only the banners.js line of base.html and the plan-009 row of ROADMAP went in.

## 2026-12-26 home PC, first tab: list pages in one pattern, steps 1 + 2 + 3 DONE, committed 2026-12-26 (not pushed)
- Audit + what changed: `.x/.artifacts/2026-12-26-list-pages-audit.md` (base = stock list).
- Step 1 (CSS): one pill size, row first line Inter 14/16px, numbers monospace 14px.
- Step 2: Needs review, Purchase returns, Damaged stock, Adjustments in the stock list pattern
  (cards with counts, live search, header row, pager). Files: `apps/stock/selectors/{returns,adjustments}.py`,
  `apps/portal/stock/views_{returns,damaged,adjust}.py`, their templates, `stock.css`, `css/payments.css`
  (review rules at the end; the PayPal tab also edits this file), `payments/review.html`, 2 new tests.
- Step 3: Products (cards per status), Users (cards + search + rows), Categories (kinds as cards, table),
  Activity log (filter row + table, no counts by design), Deliveries (cards; action cards kept). New files:
  `static/portal/css/{categories,deliveries}.css`, `templates/portal/users/_row.html` (`_card.html` deleted).
- Checks: 819 unit tests passed; browser 360/390/768/1280 clean; e2e not run. Commit only when asked; keep
  the PayPal tab's files apart (`css/payments.css` holds both).

## 2026-12-26 home PC: plan-024 PayPal QR at the counter sale BUILT, committed + pushed 2026-12-27 (owner "sob commit koro")
- **State:** the whole working tree on top of `a80c5e7` is plan-024 + the stale-message fix in `static/storefront/js/paypal.js` + notes. No migration. Owner approved the plan with all Q1-Q9 defaults ("ok koro").
- **Reviews:** plan review, code review, security audit, UI check; 2 fix rounds used (plan section 13).
- **Checks after fix round 2:** full unit suite (agent run) 8170 passed, 2 failed, 620 skipped: the known `test_env_example_lists_every_settings_key`, and `apps/orders/tests/test_races.py::test_t04...` once (timing; passed in every rerun). Main session rerun: 225 counter / PayPal / race tests passed, ruff, mypy, lint-imports, makemigrations clean. e2e (agent): counter 19, paypal 50, spa_nav 12, orders 7 passed. `test_mobile_layout.py` was not rerun after round 2 (63/64 after round 1; `/accounts/login/` @768 is the old failure).
- **Unproven:** no real PayPal capture has ever succeeded in sandbox (buyer login missing); card decline too; no real phone camera scan. Do not go live before that.
- **Tests on this PC:** run with the PAYPAL_* env vars empty, else 6 tests in `apps/fulfilment/tests/test_checks.py` fail (local sandbox keys).
- **Sandbox set-up:** `paypal_check` ok. The quick tunnel is dead, so the webhook URL in the PayPal app points nowhere: a new tunnel (`.x/.tmp/tunnel/`, git-ignored) gives a new URL to put there. The proxy forwards only the webhook path, so a phone cannot open the pay page through it.
- **Next:** owner gives the sandbox Personal login -> first real QR payment -> commit when asked.

## 2026-12-25 home PC, night: plan-012 Returns slice A built (owner approved all defaults Q1-Q14)
- **Plan:** docs/plan-012/plan.md v1.1 (review 1 folded in). Owner: "sob default approved, build soro koro".
- **Built (uncommitted):** A1 data (orders 0012 + 0013_return_guards_more, stock 0013, payments 0003, shop 0008, catalogue 0003), A2 stock `take_back`, A3a create/approve/reject + return selectors + mails, A3b receive/refund/status/profit/readers, A4 payments (start_refund + return part, sync handler, reconcile tick), A5a portal pages (`/portal/returns/`, new, detail, receive, reject/close, order Returns card, settings return window), A5b owner refund / send again (confirm page) / drop pages.
- **DBs:** dev `nrgift_dev` and e2e `nrgift_e2e_run` migrated to orders 0013, stock 0013, payments 0003, shop 0008, catalogue 0003 (dev: perishables were already not returnable; e2e: 1795 products set).
- **Scratch (git-ignored):** `.x/.tmp/plan012/` — scout notes, `a1_contract.md` (APIs between packages), `review_findings.md` (every review finding + the chosen fix), screenshots `shots/`, `ui/` (`fix2-*.png` = after fix round 2).
- **Reviews on the built code:** security-auditor (no C/H/M; L1, L2, N1, N2), adversarial architect (no blockers; major A-MA: a PayPal refund of another amount stranded the return; 11 minors), reviewer (no blockers/majors; R-1 shipping-first, R-2 money_due after a partial return, R-3 guest link expiry). Fix round 1 fixed all but A-m7 (late refund mail = follow-up); re-check PASS with 4 minors F2-1..F2-4; ui-verifier U-1..U-4; fix round 2 fixed all F2 + U (U-D, compact desktop sizes portal-wide, left as is).
- **Decisions taken by the orchestrator (tell the owner):** damaged units stay a loss in profit (cost_reversed = back-to-stock only); staff_note is in the customer's privacy export; receive with reason "damaged" starts at Damaged = asked, Back to stock = 0; "paid back" everywhere = what PayPal really refunded (`RETURN_PAID_BACK`); revenue reversed = min(goods value, paid back), goods first.
- **Checks (real, after fix round 2):** full unit suite 7805 passed, 1 skipped, 1 known fail (`test_env_example_lists_every_settings_key`, owner item); ruff / format / mypy 222 / lint-imports 7 kept / makemigrations clean; e2e on :8001 (e2e DB): test_returns_ui 4/4, test_paypal_ui 50/50, test_spa_nav 12/12, test_orders_ui 6/7 (the known flaky tax_free test), test_mobile_layout 63/64 (the known login @ 768).
- **Returns list design pass (owner 2026-12-25: "like /portal/stock/", design only):** `templates/portal/returns/list.html` now uses stock.css (count pill, 6 state cards with counts: Open / To approve / To receive / To refund / Done / All, s-toolbar, s-suptable rows with a round store/globe icon coloured by state, phone scroll + pager); list rules in `static/portal/css/returns.css` rewritten; one read-only aggregate `return_selectors.status_counts(q)` (+ `_search`), view passes icon + count, `present.list_row` adds id / status_key / counter. Checked: returns pages unit 34/34 (query cap 7 -> 8 for the cards), e2e returns_ui 4/4 + spa returns 1/1, `.x/.tmp/rlist/check.py` 360/390/768/1280 (+ dark) owner + staff: no h-scroll, taps >= 44, no console errors, 3 cards per row on phones, no cut numbers; behaviour all PASS.
- **Demo returns in the dev DB (owner 2026-12-25):** 15 returns RES-2026-000001..015 (3 requested, 4 approved, 2 received, 4 refunded by cash / card, 1 closed, 1 rejected; staff and owner authors, 4 owner exceptions) and 5 demo counter sales NR-2026-000040..044 for the received / refunded / closed ones, all through the real services (`.x/.tmp/demo_returns/seed_dev.py`, rerun-safe: a second run made 0). Checked: refund parts = ledger refund rows, orders partially_returned, stock back / damaged per line; list + all 15 detail pages 200 for owner and staff. Legacy demo orders have no stock lots, so their returns cannot be received (`.x/.ai-suggest-me/2026-12-25-returns-orders-without-lots.md`).
- **spa_nav fix:** the customers list redesign (second tab) loads stock.css now, so `test_sidebar_menu_changes_page_without_reload` checks Customers keeps stock.css and Products drops it.
- **Next:** (1) done: slice A + the customers list committed 2026-12-26 (not pushed); (2) slice B: customer return request on the storefront; (3) slice C: R17 report; (4) deploy only with the owner's OK (5 migrations).
- **Follow-ups:** `.x/.ai-suggest-me/2026-12-25-plan-012-followups.md` (A-m7 late refund mail, Send again keeps the note, stuck settle back-off), `2026-12-25-plan-012-withdrawn-exit.md`.

## 2026-12-25, second tab: customers list in the shared list pattern (committed 2026-12-26)
- Owner: "/portal/customers/ list design like our earlier list pages (products, stock, purchases, sales, orders); design only". Built on the suppliers list (stock.css `s-suptable`):
  - `templates/portal/customers/list.html` (`s-page s-listpage c-list`, head with the count pill, kept at the height of the other lists' heads), new `_cards.html` (cards with counts, see below), `s-toolbar` live search, `_rows.html` (initials avatar | name, phone · email | orders + "Paid €" | level pill | Due = open balance, "Open €" on phones; inactive muted), `stock/_more.html` (phone scroll) + `stock/_pager.html` (numbered, rows per page). The live search swaps #p-list and, out of band, the count pill and the cards (their links keep the typed words).
  - `static/portal/customers.css`: old list rules out, the block at the end added (card tones, level column, header height). Detail page rules unchanged.
  - Portal layer only (apps/orders untouched): new `apps/portal/customers/selectors.py` `level_counts(q)` (one aggregate query, mirrors `customer_rows(q, level)`), `views.py` uses `paginate` + `numbered_pager` (key `customers`, page_url always has "?") and avatar data; `customers.per_page` preference in `apps/portal/selectors.py`, `customers` in `PREF_LISTS` (`apps/portal/stock/views_stock.py`).
  - Tests: `test_level_counts_match_the_cards` (new), the chips test now checks the cards, the list query cap 8 -> 10 (+ card count, + saved rows per page; still the same for 5 and 20 customers); e2e `test_customers_activity_ui` selectors moved from `.p-chips a` to `a.s-stat`.
- Demo customers (owner 2026-12-25: "kisu demo customer entry daw"), this PC's `nrgift_dev`: 30 accounts @demo.example by `.x/.tmp/clist/seed_demo_customers.py` (one transaction, refuses a second run; unusable passwords). Real services: complete_profile, link_guest_orders (26 of the 38 demo orders linked to 24 customers; delivered + paid gave Verified by itself), grant / revoke Verified (actor SYSTEM). Cards: All 30 / Guest 4 / Registered 10 / Verified 16; one Verified (profile incomplete), one inactive, one with "Verified removed" history (Roberto Galli). Customers linked to orders cannot be deleted (orders never are).
- Verified: ruff, format, lint-imports 7 kept; mypy only the old customers/views.py:66 error + an untouched stock/present.py one. Unit customers / portal / spa shell / stock pages / orders list / coupons / placeholder routes 242 passed (+ 75 in the first run). e2e on :8005 (e2e DB): `test_customers_activity_ui` 4 passed, `test_mobile_layout -k ops_layout` 8 passed. `.x/.tmp/clist/check.py` 360/390/768/1280 (+ dark 390/1280): 0 layout fails (x / width / head and card start equal to the suppliers list), behaviour 25/25. Lighthouse mobile `/portal/customers/` 89 / 100, CLS 0 (suppliers 89 / 100).
- Then (owner "phone / email icons", then "tomar পরামর্শ approved" = cards 1 + 2 + 3 + 7):
  - Rows: a phone icon before the phone and a mail icon before the email (`.c-ct` in `_rows.html` / customers.css); on phones the contact line spans the card and wraps.
  - Cards (first 8): the owner's **To collect** amount card (existing msgid "To collect"; what every customer still owes on open orders, the search does not change it), All / Guest / Registered / Verified, **Due** (customers with an open balance; the owner sees the amount under it), **This month** (joined this month), **Inactive**. Staff get the 7 filter cards without money (the rows already show staff the open amount).
  - `ListQuery.show` (due / month / inactive; a card sets level or show, never both; the search form keeps it). `apps/portal/customers/selectors.py`: `card_counts(q, today=)` (one aggregate), `with_show`, `owed(q)` (one query, owner only), `open_orders()` = not `DONE_STATUSES` with `balance_due > 0`, the same rule as the rows' "Open" (`DONE_STATUSES` covers `with_money`'s `_NOT_COUNTED`). No new msgids.
  - Then (owner: "card size like the stock list; comment the Due card, we enable it later"): the **Due card is switched off** (its line in `views.LIST_CARDS` is a comment; `?show=due`, its count, `owed()`'s amount and the tests stay, uncomment to show it). Now 7 cards (owner) / 6 (staff).
  - Layout (customers.css) = stock.css's cards: up to 767 px three per row (104 x 95 at 360, as the stock list), the owner's amount across the top; from 768 px stock.css's one row (amount two columns; heights 114 / 82 as the stock list; a card is a little narrower, one card more). 768-1279 the label shrinks a little (coupons' rule) so "Registered" never breaks; from 1280 a count stays 22 px and only 4 / 5 digits shrink (`c-n4` / `c-n5` in `_cards.html`). Tones: Guest violet, This month teal (green is Verified, grey is Inactive).
  - Tests: `test_card_counts_match_the_lists` (every card = its list, owner money vs staff none, search narrows, card links), query cap 10 -> 11 (owner's amounts).
  - Checks (after the Due switch-off and the stock sizes): unit customers + placeholder + spa shell 165 passed; e2e customers + ops_layout 12 passed; cards.py 0 / 0 (owner + staff 360-1536, 4-digit stress); check.py 0 / 0; Lighthouse 89 / 100, CLS 0. Before: ruff / format / lint-imports 7 kept; mypy only the old customers/views.py `_StrPromise` error. Unit customers + placeholder + spa shell + stock pages + orders list + suppliers 428 passed. e2e :8005 customers + ops_layout 12 passed. `.x/.tmp/clist/cards.py` (owner + staff, 360-1536, light/dark, 4-digit stress, card taps without reload): 0 fails; `check.py` 0 / 0; Lighthouse mobile 88-89 / 100, CLS 0 (suppliers 89 / 100). Dev DB: All 30, Guest 4, Registered 10, Verified 16, Due 9 (€1,190.91), This month 15, Inactive 1.
  - Open offer: the same phone / mail icons on the suppliers list (no answer yet).

## 2026-12-25 home PC, evening: plan-025 BUILT + Change 1 (report modal), committed `d54d6dd`
- **What:** docs/plan-025/plan.md (Build notes, Review 2, Change 1 at the end).
  - Reports show in a sandboxed, scriptless iframe, with PDF (WeasyPrint 70) and Excel (XlsxWriter) downloads. No CSV anywhere (`apps/core/csv_export.py` deleted, `test_no_csv.py` guards).
  - Viewer pages, each with doc / pdf / xlsx endpoints: packing slip, receipt, supplier ledger, Tax Free month list. Products export is Excel.
  - **Change 1 (owner):** on the order detail page (slip, receipt) and the counter done page (receipt) the report opens in a `<dialog>` modal.
    - Animation: a sheet from the bottom on phones; a panel that pops in from 768 px; a paper skeleton while loading.
    - Files: `templates/portal/reports/_modal.html`, `_modal_link.html`, `static/portal/js/report-modal.js`, `.rm-*` in `reports.css`.
    - The viewer pages stay for a new tab or direct load, and for the ledger and Tax Free, which keep their filters on the page.
- **Reviews:**
  - security-auditor: no medium or worse; L1-L4 fixed;
  - reviewer: 0 blocker / 0 major; 5 minors fixed; nits fixed except the mypy override (kept, see plan Review 2);
  - follow-ups in `.x/.ai-suggest-me/2026-12-25-plan-025-followups.md`.
- **This PC:** MSYS2 + Pango installed (`C:\msys64\ucrt64\bin`, `setx WEASYPRINT_DLL_DIRECTORIES`). Another Windows PC needs the same (docs/ops/pdf-windows.md) or PDFs answer 503.
- **The owner's port-8000 server** needs a restart to load plan-025 (Python + templates). No migrations for plan-025.
- **Checks (real results, 2026-12-25):**
  - unit: full suite 7641 passed, 1 skipped, 1 known fail (`.env.example` keys), before Change 1; after Change 1: apps/portal + apps/core 1961 passed, 1 skipped;
  - ruff / format (995) / mypy 215 / lint-imports 7 kept;
  - e2e on 8001: test_reports_ui 12/12, test_orders_ui 7/7, test_spa_nav 11/11, test_supplier_refund_ui 37/37, test_supplier_pay_ui 43/43, test_mobile_layout 63/64 (the known `/accounts/login/` @ 768 tap targets);
  - modal visual check `.x/.tmp/rm_check/check.py`: 360/390/768/1024/1280 x light/dark, no small taps, no sideways scroll, no console errors (screenshots in `.x/.tmp/rm_check/shots`).

### Next steps
1. Report to the owner. Commit plan-025 only when asked, and push only when asked.
2. Owner decision: should the ledger and Tax Free open in the modal too? (Default: they stay as pages with their filters.)
3. Stale msgid "Export CSV" is left in `locale/*/django.po` (harmless; leave it for the next makemessages).
4. Later: plan-024 PayPal QR; login 768 tap targets; VPS deploy (owner OK).


## 2026-12-25 home PC, later: online orders badge BUILT (uncommitted) + plan-025 written
- **Badge (owner-approved, tasks.md spec):**
  - a red count on the Online segment of /portal/orders/ (new online orders since this user last opened the plain Online list);
  - model `portal.OnlineSeenMarker` + migration `portal 0002` (dev + e2e DBs migrated);
  - `apps/portal/services.py` (`mark_online_seen`, `ensure_online_seen_since`); `apps/orders/portal_selectors.py` `new_online_count`;
  - list view + `orders_online_badge` poll (htmx every 60 s, empty 286 for non-staff stops polling);
  - `apps/core/middleware.py` `IdleAwareSessionMiddleware` + `keep_session_expiry` (a poll never extends the 12 h idle session; swapped into MIDDLEWARE).
  - Review fixes:
    - only the plain Online list (tab All, no filter / search) clears the badge;
    - with new orders the Online link opens the plain list;
    - a modified session is still saved;
    - accepted gap: an order committed after the mark but created before it is not counted.
  - Checks:
    - unit full 7482 passed, 1 skipped, 1 known fail (`.env.example`); badge + list tests 121 passed;
    - ruff, format, mypy (201), lint-imports 5 kept, makemigrations clean;
    - e2e test_orders_ui 7/7;
    - browser 360/390/768/1280 light + dark: no sideways scroll, badge on the icon corner on phones and after the word from 768, tap Online = no reload + badge cleared, no console errors (1280 segment 36 px is the existing mouse-only rule).
  - Reviews: security-auditor (no medium+), reviewer (1 major fixed).
  - **Not committed yet** (waits for the owner's OK).
- **plan-025 Report viewer** (owner request 2026-12-25; PDF engine = WeasyPrint, owner choice):
  - `docs/plan-025/plan.md` written by the architect; adversarial Review 1 done and folded into the plan (0 blockers; M1-M9 binding changes; new owner questions Q10 ledger pages, Q11 receipt language).
  - Waits for:
    - the owner's OK on defaults Q1-Q9;
    - MSYS2 + Pango on each Windows PC (`docs/ops/pdf-windows.md` comes with WP1).
  - Build order: WP1 -> WP2 + WP5a -> WP3 + WP4 -> WP5b -> WP6. Build only after the badge is committed.

## 2026-12-25 home PC: plan-023 review + fix round (DONE)
- **Pulled** `0f71511..5200310` (4 office-PC commits). Dev + e2e DBs migrated (shop 0006/0007, orders 0009/0010, then the new orders 0011).
- **Review:** 4 agents (reviewer, security-auditor, adversarial architect, ui-verifier). No blocker. AC4 holds: Tax Free writes no money, ledger or stock.
- **Fixed** (28 items; full list in `docs/plan-023/plan.md` "Review fixes (2026-12-25)"):
  - **Numbers:** a cancelled form number can be used again (partial UNIQUE, migration `orders 0011_taxfree_number_live`). The guard trigger now also refuses an UPDATE without a state change. A reopen of a cancelled record is REFUSED when the sale no longer qualifies or the number is now on another sale (lead's default for architect Q-B).
  - **Who and when:** `forbid_own_order` in add and state changes. The replay check moved before eligibility. "Other" with a listed name maps to that operator.
  - **Checks:** the form number is checked with `exists()` before the insert (keeps it out of the PG error log). A €0 sale never qualifies. A double tap is a quiet no-op. An owner correction back to Validated restores the earlier validated time.
  - **Alerts:** the R1-2 review gets a machine code `why` and is deduped per cause.
  - **Card:** shows a warning when a live record's sale stops qualifying. The reason select is always shown.
  - **CSV:** a bad month falls back to the current month (no 500). New "Recorded on" column, built with `.only()`.
  - **Text:** a readable timeline (reason label, "state changed: Validated"). Operator names go through `clean_line`. The Payments-change alert labels the tax_free fields.
  - **Tests:** the e2e test uses a unique form number.
  - **Translations:** 2 new IT strings in `locale/it` (.po hand-appended, .mo rebuilt with polib).
  - **CSS:** the D1 Tax Free card facts use 2 columns, with the number on its own row, wrapping. D2: the order number in list rows is never cut; badges wrap under it.
- **Checks (real, 2026-12-25):** focused unit 301 passed; full unit (`apps tests --ignore=tests/e2e`, TEST_DB_NAME=test_nrgift_nb023, 25 min) 7458 passed, 1 skipped, 1 failed = only the known `test_env_example_lists_every_settings_key`; ruff, format (822), mypy (201 clean), lint-imports 5 kept, makemigrations clean; e2e `test_orders_ui` 6/6 (Tax Free test passed twice, so it can be re-run); browser 360/390/768/1024/1280 owner + staff: detail + list no sideways scroll, no cut order number, 2-column facts, no console errors (`.x/.tmp/fix023/check.py`).
- **Open owner questions from the review:**
  - Q-A: is the legal minimum per sale (as built) or per store per day? This is for the commercialista.
  - Q-C: typed-email counter sales leave the record out of the privacy export, and form numbers are kept after an erasure as a fiscal record. Is the retention period OK?
  - Reviewer minor 10: the CSV groups by sale month, and the "Recorded on" column is now added. Is that enough?
- Deferred ideas: `.x/.ai-suggest-me/plan-023-followups.md`.
- Servers: none started by Claude is running (the e2e server on 8001 is stopped; the temp review sessions are deleted).
- e2e DB test data from this review: sales 000717, 000719 (long number GBX-7…-ABCD), 000720, 000721 and more from the e2e runs.

## 2026-12-24 late, office PC: HANDOVER (step 1 is now DONE, see above)
- **Pushed in this commit:** plan-023 Tax Free BUILT (not yet reviewed) + the orders list change "All / Online / Counter as a small segmented control at the start of the search row" (owner request; icons only below 768 px, words from 768 px).
- **On the other PC first:** `git pull`, then `uv run python manage.py migrate` (new: shop 0006 + 0007, orders 0009 + 0010; without them /portal/orders/ gives a 500), and migrate the e2e DB too. Restart the dev server, Ctrl+Shift+R.
- **Checks that ran on this PC (real results):** see the commit message / plan-023 Build notes: unit full suite 7281 passed, 1 skipped, 1 failed (the known test_env_example_lists_every_settings_key); ruff + format clean; mypy 201 files clean; lint-imports 5 kept; e2e test_orders_ui 6/6, test_settings_ui 21/21, test_spa_nav 11/11; orders list at 360/390/768/1280: no sideways scroll, no console errors (only the known 20 px caption labels).
- **Next, in owner-approved order ("sob approve", one by one):**
  1. plan-023 review: reviewer + security-auditor in parallel, plus the adversarial architect pass (touches orders); ui-verifier on the order detail Tax Free card, Settings > Payments (2 new fields), the TF filter; fix round; then commit/push.
  2. **New online orders badge** (owner 2026-12-24, approved): spec in `.x/.task/tasks.md` (top of Next). Red count on the Online tab, per-staff "seen" marker in the DB, htmx poll every 60 s, cleared when the Online tab is opened.
  3. plan-024 "PayPal QR at the counter": write + adversarial review + build (counter sale held unpaid with stock reserved until a verified capture, D0006).
  4. Login page 768 px tap targets (`.x/.ai-suggest-me/2026-12-24-login-768-tap-targets.md`).
  - Later, owner only: PayPal sandbox keys in the VPS .env; VPS deploy of plan-022/023 (needs the owner's explicit OK).
- **Also pushed (last commit):** /portal/deliveries/ design pass (owner request): cards no longer stretch to the row height, status + Due pills together in the card head, compact Map / Call / WhatsApp row (Call uses the phone icon), collect form fields + buttons side by side from 768 px, Show QR with an icon, full width, 3 columns from 1440 px (`static/portal/css/sales.css` `.sa-dlv` block, `templates/portal/deliveries/_card.html`, `list.html`). Checked: unit test_deliveries 12/12; 360/390/768/1280 no sideways scroll, no console errors, no tap target under 44 px. Not run: e2e files that open deliveries; at 360 px the order number sits on its own line under the name.
- Small known look: at 360 px the search box in the orders row is narrow (placeholder cut to "Numbe..."); fine for now, maybe a shorter phone placeholder.

## Current goal
No plan is in progress. plan-010 Offers and the 2026-12-23/24 design passes (orders list, order detail + related pages, counter sale) are done, committed, pushed and deployed (VPS `b09e412`). Next: whatever the owner asks (deploy, the next ROADMAP plan, or more design passes; reports only when the owner says so).

## Where it stopped (2026-12-24, home PC)
- Last work: counter sale redesign (add-on 4 below), before it the order detail + related pages redesign (add-on 3), the orders list cards with amounts (add-ons 1-2), plan-010 Offers (section "plan-010 built" below). Details of each are in the sections below.
- Dev DB on the home PC (`nrgift_dev`): migrated to `marketing 0002`; demo offer `christmas-offers`; 38 demo orders NR-2026-000001..000038 (only on this PC's DB; another PC's dev DB does not have them).
- Dev DB on the office PC (`nrgift_dev`, 2026-12-24, owner: "order list ee demo data daw, 30/40ta"): 43 demo orders NR-2026-000136..000178 made with the real services by `.x/.tmp/olist/seed_demo_orders.py` (git-ignored, office PC only; one transaction, refuses a second run). 30 demo customers `@demo.example` (Verified), EXPRESS + COD CapZones for their Florence CAPs. Statuses: 19 delivered (9 counter sales, 3 from Dec 2025), 6 confirmed, 6 new (2 standard / PayPal awaiting payment), 4 shipped, 2 ready, 2 expired, 1 each rejected / cancelling / cancelled / delivery refused; 2 needs review, 2 open cancel requests. Money only cash / card terminal / bank transfer. Stock checks clean; every order detail 200.
- Office PC 2026-12-24 (later): orders summary cards resized to stock.css size (`static/portal/css/orders.css`, `.o-stats .s-stat-sub` in the icon row below 1280 px, inline after the label from 1280); `tests/e2e/test_spa_nav.py` sidebar test fixed (orders now keeps stock.css; checks the swap on Customers); e2e spa 11/11, orders_ui + mobile_layout 67/68 (the 1 fail = login page at 768, pre-existing, see `.ai-suggest-me/2026-12-24-login-768-tap-targets.md`); unit test_orders_list 13/13. **plan-022 written** (`docs/plan-022/plan.md`, Review 1 written in); waits for the owner on Q1-Q5 and the go to build. Nothing committed yet.
- **plan-022 BUILT** 2026-12-24 office PC (see status.md row). Deploy to VPS NOT done (needs owner OK): migrations shop 0006_manual_confirm + orders 0009_detail_change. Next in owner-approved order: plan-023 Tax Free build, then plan-024 PayPal QR at the counter (write + adversarial review + build), then the login 768 fix. `.x/.tmp/e2e_settings.py` on this PC now carries the PayPal dummies (`e2e-dummy-client-id`, FAKE client) needed by tests/e2e/test_paypal_ui.py.
- Servers: none started by Claude is running (e2e server on 8001 stopped). The owner's server on port 8000 needs a restart + Ctrl+Shift+R to show the new templates / CSS.

## Start on another PC
1. `git pull` (main). No new Python / JS dependency in this push.
2. `python manage.py migrate`: `marketing 0002_offers` runs `CREATE EXTENSION IF NOT EXISTS btree_gist`; if the DB role may not create extensions, run that once as the postgres superuser first. The e2e DB needs the same migrate.
3. Restart the dev server and hard-reload the browser (Ctrl+Shift+R).
4. Read the sections below (plan-010, the add-ons) for what changed and how it was checked.

## Next steps
1. Done 2026-12-24: VPS deployed (`b09e412`, dev DB copy; steps and checks in `.x/.memory/vps.md`). Next deploys: `deploy/update.sh`, runbook `docs/ops/deploy.md`.
2. Owner decision: the colour of the storefront `.eyebrow` text (`.x/.ai-suggest-me/2026-12-23-eyebrow-contrast.md`).
3. Deferred plan-010 follow-ups: `.x/.ai-suggest-me/plan-010-followups.md` (Omnibus 30-day lowest price, bulk add to an offer, Site-view offer price).
4. Next plan or design pass: ask the owner (ROADMAP order). Reports: do NOT redesign until the owner asks.

## Open questions for the user
- The eyebrow colour, and the plan-010 follow-ups above.
- Older open items: `.x/.ai-suggest-me/2026-12-22-*` (return credit confirm, apply credit to due, staff credit probe); the `.env.example` keys (the one failing unit test); Sendcloud / Google / PayPal / SMTP keys.

## plan-010 built (2026-12-23 evening), now committed
- **Built in order:** OF-B orders seam, OF-A marketing core (migration `marketing 0002_offers`, btree_gist), OF-C storefront and OF-D portal, OF-E e2e / seeds / i18n. Every package had a reviewer pass, and the UI packages had a security-auditor pass too; all findings were fixed. The file map is in the plan's Build notes ([docs/plan-010/plan.md](../docs/plan-010/plan.md)).
- **Last fixes:** products table name column (Offer price column from 1200 px, e2e `test_catalogue_layout` 21 passed, `test_offer_portal_ui` 5 passed); offer form Undo for a removed product; home hero offer placeholder without an image; shop CLS on phones (`static/storefront/js/js-flag.js` in `<head>` without defer; `test_shell.py`, `test_contact_views.py`).
- **e2e DB:** migrated; the offers are seeded by `tests/e2e/offer_seed.py` (`zz-winter` active).

## How to verify (last real results, 2026-12-23 evening, this PC)
- **Static:** `ruff check .` clean; `ruff format --check apps tests` 803 files ok; `mypy` 197 files clean; `lint-imports` 5 kept / 0 broken; `makemigrations --check` no changes.
- **Unit:** full `pytest` (`TEST_DB_NAME=test_nrgift_full`, 17 min): **7226 passed, 581 skipped (e2e without `-m mobile`), 1 failed**. The failure is the known `test_env_example_lists_every_settings_key`. Log: `.x/.tmp/adj/full_suite.txt`.
- **e2e (port 8001, run one file at a time):**
  - `test_offer_portal_ui` 5 passed.
  - `test_offer_storefront_ui` 12 passed.
  - `test_storefront_ui -k "not zz_contact"` 7 passed and 12 skipped (no seeded multi-variant product).
- **UI:** `.x/.tmp/adj/of_ui.py` at 360 / 390 / 768 / 1280 (+ dark on the portal): no sideways scroll, no console errors. The only flags are the known `pc-link` tap-size false positives (the card-wide `::after` is the tap area).
- **Lighthouse mobile:**

  | Page | Performance | Accessibility | CLS |
  |---|---|---|---|
  | `/portal/offers/` | 89 | 100 | – |
  | `/it/negozio/` (offer active) | 95 | 98 | 0 |
  | `/it/negozio/?offer=all` | 95 | 98 | 0 |
  | `/it/` | 94 | 95 | 0 |
  | Offer product page | 95 | 95 | 0 |

  Accessibility on `/it/` and the product page is 95 because of the eyebrow contrast, which is older than this work. Reports: `.x/.tmp/lh/of_fix_*.json`.


## Orders list in the stock / purchases list pattern (2026-12-23, second tab; now committed)
- Owner: "/portal/orders/ design thik koro", then rejected an own design: "follow the stock list pages, one pattern for the whole app, no list with its own design; and the gap under the top bar". Owner approved a small count query for the status cards (portal layer only, `apps/orders` untouched).
- Files:
  - `templates/portal/orders/list.html`: `s-page s-listpage` + `.p-head` with the `p-count` pill (the gap under the header is gone: stock.css `margin-bottom: 0`); `s-stats` one card per tab (All / New / Confirmed / Shipped) with its count; `s-toolbar` form = live search + Filters button (`details[data-popover]` panel: "Show only" chips, Delivery / Channel selects, Clear / Apply); filter tags under the toolbar; `#p-list`.
  - `templates/portal/orders/_rows.html`: the purchases row (`s-table s-ptable o-table`, `s-row s-prow o-srow`, `s-pdate`, `s-pno` + Review / Cancel-request mark (icon, word from 1280 px), `s-psup` customer or "Counter sale", `s-meta` time · pcs / delivery, `s-pf` Total, strip Payment | Status); review = red tint, cancel request = amber (like due / over); `stock/_more.html` (phones scroll) + `orders/_pager.html` (desktop). Also used by Home "Latest orders" and the customer page: both now load `stock.css`.
  - `static/portal/css/orders.css`: old list rules and the rejected `.or-*` row / segment design removed; new end block: card tones (new amber, confirmed blue, shipped green, dark too), cards 2x2 under 410 px (labels did not fit 4 across), Filters panel + tags, row tints + marks, column widths (768: date | order | payment | total | status; 1280: + items / delivery column), payment pill as big as the status pill.
  - `apps/portal/orders/selectors.py` (new) `tab_counts(qs)`: one aggregate query; `apps/portal/orders/views.py`: counts on the full page only (the live-search partial skips them, as purchases keeps its cards), `pager.page_url` always carries "?" (catalogue.js appends "&page=N"; it 404'd without filters).
  - `templates/portal/orders/_pager.html`: per-page select `data-combo data-autosubmit` (as stock). `static/portal/portal.js`: popover close also for `details[data-popover]`.
  - Tests: `apps/portal/tests/test_orders_list.py` `test_tab_counts_match_the_tabs` (new) + scroll-window URL asserts in `test_pager`.
- Verified: ruff, format, lint-imports 5 kept; mypy: 9 errors, all in untouched files (present.py, accounts/permissions.py, stock/forms.py, stock/texts.py). Unit orders list / labels / detail / actions / owner / home / customers / portal / spa shell / fx2 / fx3 orders + deliveries: 200 passed, then test_orders_list 10 passed after the page_url fix (TEST_DB_NAME=test_nrgift_design). Browser (:8005, e2e DB): `.x/.tmp/olist/check.py` 360/390/768/1280 (+ dark 390/1280, Filters open, Home, filtered): no h-scroll, taps >= 44 px, no console errors; head / cards / toolbar / table share x, width and 14 px gaps with the purchases list. `behave.py` 29/29 pass (tab card no reload, live search, Filters apply + tags + dot, Escape, cards = counts, phone scroll loads more, desktop page 2 no reload). The Deliver row button (carrier delivered filter) was not seen in the browser (no such order in the e2e DB); a unit test covers it. e2e suites and Lighthouse not run.
- Demo data (owner 2026-12-23: "demo transaction koro dhekar jonno", chose the dev DB knowing orders can never be deleted): 38 demo orders NR-2026-000001..000038 in `nrgift_dev` (seed script `.x/.tmp/olist/seed_demo_orders.py`, one transaction, refuses to run twice). Every status (new, confirmed, shipped, ready, delivered, cancelling, cancelled, rejected, expired, delivery refused), 9 counter sales, 2 needs review, 2 open cancel requests, 2 carrier delivered (Deliver button), part paid / deposit / unpaid, 3 from Dec 2025. Emails @demo.example; money only cash / card terminal / bank transfer (no fake PayPal rows). Checked with the test client: list, filters, detail, Home, Customers 200.
- 2026-12-24 add-on (owner: "no amount like the stock page?", chose the recommended option): the cards now carry money, visible to every portal user (as Home; no cost / profit). `apps/portal/orders/selectors.py` `tab_counts` became `list_summary(qs) -> ListSummary` (still one aggregate: counts + Σ total per tab, the All value without rejected / expired / cancelling / cancelled / delivery refused / returned; To collect = Σ balance_due > 0 over Confirmed / Shipped / Ready = the "Payment due" filter). `views.py` `_collect_card` (link turns `f=due` on with tab All, a second tap off; `DUE` constant). `list.html`: first card "To collect €X · n orders" (stock's Value card markup, an `<a>`), tab cards show `s-stat-sub` amounts (purchases pattern). `orders.css`: `.o-collect` tint, phones: money card full width then 4 across (2x2 under 410). Tests: `test_cards_show_the_value_of_each_tab`, `test_to_collect_matches_the_due_filter`, `test_to_collect_card_turns_the_due_filter_on_and_off`; test_orders_list 13 passed; portal -k order/home/customer/spa/shell/deliver/label 416 passed; ruff + format OK; mypy: the same 9 old errors in untouched files; lint-imports 5 kept. Browser on :8000 dev (`.x/.tmp/osum/ui.py`, `tap.py`): 360/390/768/1024/1280/1440 light, 390/1280 dark, staff 390/1280: no h-scroll, cards >= 44 px, no cut text, no console errors; tap To collect = no reload, 5 due rows + "Payment due" tag, tap again = off. Dev numbers: To collect €428.21 · 5, All 38 / €4,943.10, New 5 / €807.70, Confirmed 6 / €681.50, Shipped 6 / €904.60.
- 2026-12-24 add-on 2 (owner: "Payment due / Clear filters tags are not needed, the cards filter"): the filter tag row (`.or-active`, `.or-tags`, `.or-clear`) is gone from `list.html` and `orders.css`; the Filters button keeps its dot + a screen-reader "(in use)", the panel keeps Clear filters, the empty state keeps its button. Also fixed (old bug): on phones (< 640) the Filters panel is now a sheet fixed above the bottom bar; before, on a short list Apply / Clear filters stayed under the bottom bar and could not be tapped. Checked on :8000 (`.x/.tmp/osum/notags.py`, `panel.py`): 360x640/900, 390x844, 768, 1280: no tag row, no h-scroll, panel buttons reachable, panel Clear filters no reload, no console errors. Portal -k order/home/customer/spa/shell passed.
- 2026-12-24 add-on 3 (owner: "redesign /portal/orders/NR-2026-000021/ and its related pages, take the purchase entry/update/view pattern as a hint; do NOT touch reports"): committed + pushed 2026-12-24.
  - **Order detail** (`templates/portal/orders/detail.html`, `_head`, `_customer`, `_lines`, `_money`, `_actions`, `_more`, `_shipment`, `_timeline`, `_owner`; `orders.css` detail block rewritten; `present.py` adds `pcs`): purchase view pattern (`s-page s-purchase s-pview o-detail`): sticky `p-edithead s-head` (← back, "Order NR-…", status / payment pills, total, slip + receipt icon buttons, main action from 1024 px); Details card (`s-facts`, `.o-meta` kept for e2e), Products (`s-dbox`, sums), Payment card (`s-paysum` cells + `s-paylist`, Record payment folded inside it), Next step, Shipment, More actions, Owner (cost / profit, money panel, sorry coupon), Timeline folded. Phones: one column in order next → products → payment → shipment → more → owner → timeline; the bottom `.o-sticky` main action stays. From 1024 px: main column + 300–340 px side column (stock.css `grid-area` names reset under `.o-detail`).
  - **Related pages, same pattern** (← back head, "number · customer", Total / Paid / Due cells, the action and "Back to the order" side by side): `orders/owner_action.html`, `coupons/sorry.html` (type is the purchase `s-seg` segmented control), `orders/label_error.html`, `payments/collect.html`, `payments/order.html` (money panel: sticky head, ledger as `s-paylist` rows, corrections folded as summary buttons, from 1024 px balance / credits / attempts in a right column; every form, field and value unchanged), slip / receipt top bar (← back, title, Print; paper unchanged). CSS: `orders.css` `.o-actpage`, `.o-printbtn`; `payments.css` money panel + collect block (`.pm-page` scoping beats the old `sales.css` `.pm-more` box). The 409 seen on collect loads is by design (`collect` view answers 409 when nothing is left to collect).
  - **Test fix:** `tests/e2e/test_mobile_layout.py` had `/portal/offers/` (owner only, plan-010) in the staff page list -> moved to the owner list.
  - **Checks:** portal unit `-k "order or counter or coupon or record_payment or slip or receipt or label or fx2 or fx3 or customer or home or spa or shell or payment or money or collect"` **639 passed**; e2e (port 8001, one file at a time) `test_orders_ui.py` **4 passed**, `test_mobile_layout.py -k ops_layout` owner **4 passed**, staff **4 passed** after the test fix, `test_paypal_ui.py -k collect` **2 passed**; ruff OK. Browser on :8000 dev (`.x/.tmp/osum/heads.py`, `relcheck.py`; temp owner sessions with a reauth record, deleted afterwards): orders 6/7/10/16/21/25 and the related pages at 360/390/768/1024/1280: no h-scroll, taps >= 44 px under 1024, no console errors; dark mode 390/1280 checked. Reports untouched.
- 2026-12-24 add-on 4 (owner: "now fix the design of /portal/counter-sale/ too"): committed + pushed 2026-12-24. Design only, every id / name / htmx call / posted field unchanged.
  - `templates/portal/counter/sale.html`: purchase pattern (`s-page s-purchase sa-counter`, loads stock.css): sticky ← head; **Products** card (search, results, the ticket); **Customer and discount** card (owner: customer search or "Link a customer"; staff: "Discount") holding `#coupon-box`; **Payment** card (method as the purchase `s-seg` radios, Reference hidden by CSS when Cash is chosen) + `.sa-bar` (Total + Complete sale). The sale form now holds only the payment fields; the ticket inputs join it through `form="sale-form"` (htmx 2 reads `form.elements` / `FormData`, checked). Phones: `.sa-cols/.sa-main/.sa-side/.sa-payform` are `display: contents`, so the bar (total + Complete sale) sticks above the bottom nav over the whole page; from 1024 px: products left, the two cards right (sticky when the screen is >= 700 px tall).
  - `_quote.html`: ticket lines like purchase lines (joined − qty + stepper, line total, close icon; container query 500 px = one row under a PRODUCT / QTY / TOTAL header), error line with the red inset bar, customer row tinted, savings chip + coupon line under a rule. `done.html`: `p-confirm` card, check icon, "number · Paid by", green Total cell, New sale + Receipt. CSS: `static/portal/css/sales.css` counter + done blocks rewritten (deliveries / record payment rules untouched).
  - **Checks:** counter unit tests (portal + orders + marketing offer uses) **77 passed**; portal `-k "order or counter or coupon or sale or shell or spa or static or template or style or home"` **391 passed**; e2e (port 8001) `test_orders_ui.py` **4 passed** (two-item sale -> done -> receipt; staff quote no console error), `test_mobile_layout.py -m mobile -k ops_layout` **8 passed** (owner + staff). Browser on :8000 (`.x/.tmp/osum/counter.py`): 360/390/768/1024/1280 owner with 3 lines + coupon + card method, staff 360/1280, dark 390/1280, done page 390/1280: no h-scroll, taps >= 44 px under 1024, no console errors. The chosen-customer row and an error line were checked by injecting the same markup (dev DB has no customers); nothing was written to the dev DB.
- Parked (owner stopped it: "I did not say which design"): a started Settings redesign, templates only, in `.x/.tmp/forms2/settings-wip/` (not applied).

## Committed in `c9126e5` (2026-12-23, pushed 2026-12-24): earlier design passes
- Coupon list redesign; product pages design pass (`static/portal/products.css`); purchase / return History shows old -> new, newest first; item-wise stock on adjustments; login brand panel on every desktop; server-loaded supplier dropdown (20 a page) + one Save on the supplier page. Each was verified when built (see git log / the plan notes); `e1f7bca` = back arrow trail, supplier view/edit, full-width forms, New supplier dialog; `f82b973` = supplier pages redesign.

# History (older sessions)
## 2026-12-22 morning: plan-020 (committed 4e4d40d, not pushed; this was the top of RESUME)
_Last updated: 2026-12-22 (home PC). **plan-020 is built, reviewed, verified and COMMITTED locally (owner 2026-12-22: "commit now, no push yet"); NOT pushed.** Before it, HEAD was 795f225 (pulled from the office PC). The VPS still runs 93c274f: not deployed (a deploy needs `migrate` for stock 0006 – 0010)._

### Current goal
plan-020 Supplier payments, credit, ledger (`docs/plan-020/plan.md`, see "Build notes (2026-12-22, home PC)" at its end). Next: the owner's word on commit / push / deploy, then plan-021 Purchase returns.

### Where it stopped
- **plan-020 built** (in the local commit after 795f225, see `git log`; not pushed):
  - Data: `stock 0008_supplier_payment` (SupplierPayment + `PurchasePayment.supplier_payment` + triggers), `0009_purchase_alloc_guard` (a purchase holding a live allocation keeps its supplier and cannot be voided), `0010_allocation_not_on_voided` (no allocation on a voided purchase; reverse refuses while supplier payments exist). **This PC's dev DB `nrgift_dev` and the e2e DB `nrgift_e2e_run` are migrated to 0010.**
  - Services: `apps/stock/services/supplier_payments.py` (`pay_supplier`, `void_supplier_payment`), `credit.py` (`lock_supplier`, `place_credit`, `void_purchase_payments`, `release_excess`), changes in `purchases.py` (Supplier lock first, credit placed on receive, "Paid now" removed), `purchase_edit.py`, `purchase_payments.py`, `pay_state.py`, `suppliers.py` (no_key locks). Command `convert_overpaid` (`--dry-run`).
  - Selectors: `apps/stock/selectors/supplier_payments.py`, `supplier_ledger.py` (raw SQL, params only).
  - Portal: Pay supplier `/portal/suppliers/<id>/pay/` + its void page; supplier page (Due / Credit pills, Pay supplier, Ledger, Payments); ledger `/portal/suppliers/<id>/ledger/` + `ledger.csv` + picker `/portal/reports/supplier-ledger/` (Reports menu, owner only); purchase page shows parts of supplier payments by role; new-purchase form has the credit hint and no "Paid now". JS `static/portal/supplier-pay.js`; CSS in `stock.css`.
  - Docs: plan-020 status + build notes, plan-004 H4b note, plan-018 note ("Paid now" removed).
- **Reviews:** reviewer, security-auditor, architect adversarial (review 3), fix round 1; ui-verifier; architect second pass (review 4: no Blocker / Major), fix round 2. Details in the plan's build notes.
- **Shared fixes in the same work (not plan-020 only):** date picker shown input `role="combobox"` (`static/portal/datepicker.js`); "1 line · n pcs" singular on the supplier and purchase pages.
- **e2e server on port 8001:** stopped at the end of the session.

### Next steps
1. Push only when the owner says so (commit done 2026-12-22; owner: "push korar dorkar nay ekhon"). Another PC cannot resume plan-020 until it is pushed.
2. Ask the owner: deploy to the VPS? Only on an explicit yes: back up the VPS DB, `migrate` (stock 0006 – 0010), then `python manage.py convert_overpaid --dry-run`, check the list, then run it for real (Q11).
3. Owner decision: the staff credit probe (`.x/.ai-suggest-me/2026-12-22-plan020-staff-credit-probe.md`, 3 options).
4. Then build plan-021 Purchase returns (`/orchestrate plan-021`, approved 2026-12-21).
5. On another PC: `git pull`, `pip install`, `python manage.py migrate` (stock 0008 – 0010 are new).

### Open questions for the user
- Push plan-020? Deploy (needs migrate stock 0006 – 0010 + `convert_overpaid`)?
- Staff credit probe: keep / owner-only credit placing / hide the credit line from staff?
- Older, unchanged: plan-018 R13 switch for old purchases; `.env.example` keys (the one failing unit test); Sendcloud / Google / PayPal / SMTP keys; Italian wording.

### How to verify (last real results, 2026-12-22, this PC)
- Static: `ruff check .` clean; `ruff format` clean; `mypy` 192 files clean; `lint-imports` 5 kept / 0 broken; `makemigrations --check` no changes.
- Unit (full, 3 parallel parts with `TEST_DB_NAME`, after fix round 2): `apps/stock` **643 passed**; `apps/portal` **1449 passed, 1 skipped**; the rest (`apps tests --ignore=tests/e2e --ignore=apps/stock --ignore=apps/portal`) **4539 passed, 1 failed** = only `test_env_example_lists_every_settings_key` (owner's `.env.example` keys). Logs `.x/.tmp/plan020/r2_*.log`.
- e2e (server `PYTHONPATH=".x/.tmp;." DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python manage.py runserver 8001 --noreload`; run e2e FILES ONE AFTER ANOTHER): `tests/e2e/test_supplier_pay_ui.py` **41 passed** (after fix round 2); `tests/e2e/test_stock_ui.py` **119 passed, 4 failed** only while the PC went to sleep (`net::ERR_NETWORK_IO_SUSPENDED`, run took 2 h); the failed layout tests (payment void + suppliers pages) rerun: **12 passed**.
- UI (ui-verifier + fix round 2 check `.x/.tmp/plan020/check3.py`): ledger / picker / supplier / new purchase at 360 / 390 / 768 / 1280 (+ dark): 0 layout problems, 0 console errors; print shows the purchases paid; Lighthouse mobile Pay supplier 92 / 95, ledger 92 / 94 (perf / a11y; thresholds 85 / 90) — measured before the combobox fix.
- `tests/e2e/test_spa_nav.py` 11 passed after fix round 1. Not run after plan-020: the other e2e files (account, cart, checkout, coupons, orders, paypal, storefront, users, mobile_layout, portal_shell).


## 2026-12-19 – 21 (committed ae2c94b, 099598d, 795f225; this was the top of RESUME before 2026-12-22)
_Last updated: 2026-12-21 (office PC). Everything below "2026-12-21 session" is committed and pushed (owner asked). The VPS still runs 93c274f: not deployed (a deploy needs `migrate` for stock 0006 + 0007)._

### 2026-12-21 session (committed)
- **English-only portal (D0012):** `apps/accounts/language.py` (`language_of(user)`: staff/owner -> en, customers -> User.language). The middleware makes /portal/ and /accounts/login/ English; other /accounts/ pages keep the browser language for customers. Staff alerts and mails are English. The language switch was removed from the portal (profile menu, bottom bar, users form, `set_language` view + service).
- **Purchase form:** every field the same height (48 phones / 38 desktop); the New supplier button is a square "+" icon.
- **Sheets/modals** (Add product, New supplier, Choose a product): scrim + fade/slide animation, title + round close, no page shift (`nrSheetNoScroll` scrollbar compensation). Bill total shows once on the edit page.
- **Date picker** (`static/portal/datepicker.js` + `.css`, loaded by the base): every `<input type=date>` in the portal gets a calendar (bottom sheet on phones, popover from 768 px, Today/Yesterday, month view, keyboard). The native input stays hidden and is submitted. `data-datepicker="off"` opts out.
- **plan-019 Confirm purchase (built):** `Purchase.confirmed_at/by` (stock 0007). A confirmed purchase is never edited (owner included); only the owner may void it; payments still work. Confirm = owner, or the staff author inside the 24 h window. Excl.-IVA without a bill total cannot be confirmed. Existing purchases stay unconfirmed. Tests: `apps/stock/tests/test_purchase_confirm.py`, `apps/portal/tests/test_purchase_confirm_pages.py`. Reviewer: no blocker; its minor fixes are applied. **Local dev + e2e DBs are migrated to 0007.**
- **Checks at commit time:** unit 6419 passed + 1 known fail (`test_env_example_lists_every_settings_key`: PICKUP_PIN_KEY missing in `.env.example`, an owner item); stock e2e 123 passed; portal shell e2e passed; ruff / mypy / lint-imports / makemigrations clean.

### (DONE 2026-12-22: plan-020 built, see the top) was NEXT: plan-020 and plan-021
- `docs/plan-020/plan.md`: supplier payments spread over several purchases (oldest first, editable), **supplier credit** (overpay -> credit, used by itself on the next purchase save, "Paid now" removed from the new-purchase form), overpaid -> credit, **supplier ledger** (query-based, running balance, Due/Credit, CSV for Italian Excel). Reviews 1-3 are at the end of the file and override the earlier text.
- `docs/plan-021/plan.md`: **purchase returns** (lines picked purchase-wise from lots with their rate, the return becomes supplier credit, optional cash refund, no edit / void only). The Damaged -> supplier and Adjustments "Return to supplier" paths are removed. Review 1 fixes are at the end.
- **APPROVED by the owner 2026-12-21: all 11 defaults below. On /resume, START BUILDING plan-020 right away (/orchestrate plan-020); do not ask again.** Then plan-021.
  - plan-020: Pay supplier owner only; inactive suppliers payable; credit counted on its paid day; untracked purchases left out of the ledger; one-time `convert_overpaid` after deploy; purchase void turns paid cash into credit; CSV `;` + decimal comma.
  - plan-021: returns owner only; old SupplierCredit notes read-only; typed credit allowed (warning > 1.25x); staff see "Returned: n pcs".
- Build order: plan-020, then plan-021.

### Current goal
plan-018 (owner 2026-12-20: "a purchase needs a transaction no, a payment type and a payment amount; when something is due, show the due, and colour it"). Owner answers (all Recommended): the system makes the number; the due is paid later in instalments ("Add payment"); amounts follow the cost rule (owner, author for 24 h; other staff see only the colour and a Due / Paid mark). Next: the user decides the VPS deploy.

### plan-018 (2026-12-20, built)
- **Data (stock 0006, hand-written):** `Purchase.number` (`ACQ-YYYY-NNNNNN`, Postgres sequence + `stock_purchase_next_number()` db_default; old rows backfilled in id order), `bill_total` (null; required when the rates exclude IVA), stored `pay_state` (untracked = old rows / unpaid / partial / paid; refreshed under the Purchase row lock, frozen at void); `PurchasePayment` ledger (append-only trigger: only a one-time void; no delete). **Both DBs migrated:** e2e `nrgift_e2e_run` and the owner's dev `nrgift_dev` (1 purchase -> `ACQ-2026-000001`, untracked), so the 8000 server keeps working.
- **Code:** `apps/stock/rules.py` (payable / pay_state / due / overpaid), `selectors/purchases.py` (`with_money`, `pay_summary_with_cost`, `due_sum_with_cost`, `payments_with_cost`, `payment_with_cost`, `show_condition`, Due card), `services/pay_state.py` (leaf), `services/purchase_payments.py` (`add_payment`, `void_payment`), `services/purchases.py` (payment on entry, bill total, void voids payments), `services/purchase_edit.py` (bill total), `checks.check_purchase_pay_state` (hourly). Portal: `forms.py` (pay_mode full / part / later, nothing preselected; `PaymentForm.pay_method` — never a field named `method`), `views_purchases.py`, new `views_payments.py` (`purchase_pay`, `payment_void`), urls, texts / activity labels, templates `_rows`, `list`, `form`, `detail`, `void`, new `pay.html`, `payment_void.html`, `static/portal/stock.css`; 51 IT msgids (polib).
- **Review round:** reviewer (no blocker; 1 test gap + 5 nits) and security-auditor (1 low: no-store) — all fixed with tests: `no-store` on detail / pay / payment void / purchase void; deterministic post-lock replay race test (`pg_locks`), mutation-checked; render-time money check test; bill total asked before the part amount; `show="due"/"voided"` without author / day; demo seed passes a bill total; voided card hides "Paid".
- **UI fixes from screenshots:** "Total" instead of "To pay" (both were "Da pagare"); 3 summary boxes in a row on phones; the number never breaks; detail title wraps instead of "ACQ-2026..."; "Add payment" not full width on desktop; void link says "Annulla pagamento". e2e `_tap` scrolls to centre (the bottom bar's "+" covered the Save button's centre at 360 px).
- Plan docs: `docs/plan-018/plan.md` (v1.1 + Build notes), plan-004 S2 note (a payment status is not money), ROADMAP row.
- **List columns (owner follow-up, same night: "the list does not show transaction no, payment type, amount, due"):** the owner's dev DB has one untracked purchase, so the old combined "Payment" cell showed nothing. Now `_rows.html` + `list.html` header: Date | Transaction no · Supplier | Items · Entered by (>= 1280 px) | Payment type | Total | Paid | Due; phones: number + supplier + "Total" on top, a strip of 3 labelled cells (Payment type | Paid | Due). "Not tracked" for old purchases, dashes for viewers outside D3. CSS scoped `.s-ptable` (`.s-pf`, `.s-pfs`, `.s-pf-l`, `.s-pdue .p-pill`); old `.s-ppay` / `.s-ppaid` rules removed. New msgid "Transaction no" = "N. transazione". Tests: `test_purchase_payment_pages.py` (`cell()` helper; owner columns, phone labels, overpaid amber, staff dashes, untracked "Not tracked"), e2e `test_e1_...` checks header / cell alignment at 1280 and 768 and the phone strip.

### Latest (2026-12-20, after the SPA work)
- **Owner report: sidebar menu groups did not open after a page change until a refresh.** Cause (reproduced): the browser ran an OLD cached `sidebar.js` (bound clicks to the first sidebar only). File names are not hashed and Caddy sends `/static/` as `immutable` 1 year, so the same would have hit every staff browser after a deploy. Fix: `config/storage.py` `VersionedStaticFilesStorage` (base.py STORAGES) adds `?v=<sha256[:12]>` to every `.js` / `.css` URL (fonts / images stay plain so preloads match the CSS); `core_tags.asset_version` follows file mtimes under DEBUG (1 s memo) so an edit makes the open tab load normally. test.py keeps plain `StaticFilesStorage`. Tests: `apps/core/tests/test_static_versions.py` (7), `test_spa_shell.py::test_portal_scripts_and_styles_carry_a_version`, e2e `test_spa_nav.py::test_menus_open_after_every_page_change`. D0011 rule 8 + memory updated. The owner's 8000 server already serves `?v=` URLs (one normal refresh needed once).
- **Purchases list redesigned like the stock list** (owner request): filter cards All / Mine / This month / Voided with counts (`?show=`; old `?mine=1` still works) + owner-only "Spent this month" card (S2: staff never get it); one filter row; table with header from 768 px (Date / Supplier / Items / Entered by / Total), date badge, phone cards with one meta line. Files: `apps/stock/selectors/purchases.py` (`PURCHASE_SHOWS`, `month_bounds`, `show_conditions`, `_list_base`, `purchase_show_counts`, `month_spend_with_cost`, `purchase_list(show=, today=)`), `apps/portal/stock/views_purchases.py` (`PURCHASE_CHIPS`, `_with_query`), `templates/portal/purchases/list.html` + `_rows.html`, `static/portal/stock.css` (scoped `.s-ptable`, suppliers untouched), i18n "This month" / "Spent this month" / ctx "purchases filter" "Voided" = "Annullati" (polib, `.x/.tmp/add_po_purchases*.py`). Tests: selectors (3 new), portal (2 new), e2e `test_e1_purchases_list_looks_like_the_stock_list` + layout `?show=month`.
- e2e test fix: `test_phone_list_loads_more_while_scrolling` loops scale with the product count (e2e DB has 510 products now).
- e2e DB only: 7 demo purchases (`ZZDEMO` products, suppliers Fiori Toscani srl / Pelletteria Rossi & Figli / Dolciaria Fiorentina, `.x/.tmp/purchases_ui/seed.py`); 190 open NEW orders freed of their localhost ip key. The owner's dev DB was not touched.

### Where it stopped (2026-12-20)
- **Also from 2026-12-19 (in ae2c94b):** portal login page redesign (right panel, phone shows only the form), stock list header (6 small summary cards, one filter row, row hover, phone layout).
- **SPA navigation (D0011), built:**
  - `templates/portal/base.html`: `<body hx-boost="true" data-shell="portal">`, `main#main tabindex=-1`, referrer + asset-version metas, `historyRestoreAsHxRequest:false`, nav.js / nav.css, all page JS from the base (page-block scripts removed).
  - `static/shared/nav.js` + `nav.css`: progress bar, shell guard (other shell -> full load), head CSS merge, scroll / focus, same-shell error pages in place, POST lock (inert body, one POST at a time), double-submit guard + submitter, unknown POST outcome -> banner (never re-sent), offline banner, asset-version -> full load after a deploy, redirect `#anchor` via the `nav-anchor` cookie, bfcache reload, `nav:done` + `html[data-nav-seq]` / `html[data-nav-pending]` for tests.
  - `apps/core/middleware.py` `HtmxBoostMiddleware` (boosted = normal page; `Vary`; `HX-Push-Url: false` on a POST answered in place; `nav-anchor` cookie), `core_tags.asset_version`.
  - Opt-outs: logout, language form, CSV exports, account / password / MFA links (`portal-account` shell), money + owner-action pages (`portal-plain` shell, plan-008 R2), 403 "/" link. Lists: `#p-results` `hx-disinherit`, explicit pager / thead attributes; previews `hx-disinherit="*"`.
  - JS made re-entrant: sidebar.js, theme.js, portal.js, stock.js, catalogue.js.
  - Caddy log drops `Hx-Current-Url`; 3 IT/EN msgids (error / offline / reload) compiled.
  - Architect adversarial review: no blocker; F1-F6 + N1-N9 applied (listed in D0011); N10 + `no-store` + boosted re-auth e2e -> `.x/.ai-suggest-me/2026-12-20-portal-no-store-and-reauth-e2e.md`.
  - Re-auth-gated coupon / customer forms stay boosted: allauth `is_ajax` ignores HX headers, so a boosted POST that needs the password is stashed, the reauth page loads fully, and the POST is replayed (checked in coupon + customers e2e).
- **Tests added / changed:** `apps/core/tests/test_boost_middleware.py`, `apps/portal/tests/test_spa_shell.py`, `tests/e2e/test_spa_nav.py` (10), `tests/e2e/spa.py` `page_change` (all portal e2e now use it instead of `expect_navigation`), stock seed uses `timezone.localdate()`, stock / ops logins retry after clearing rate buckets + cache (`ops_seed.clear_rate_buckets` now also clears the cache), variant test waits for the option POST.
- **Small fix found in screenshots:** stock "Value" card shrinks a long amount (`is-long` / `is-xlong`) instead of breaking it over two lines at 360-390 px.
- **e2e DB:** the 3 open orders of the localhost IP key got `placed_ip_key=''` (e2e DB only) so the last checkout test can place an order. The e2e server (port 8001) is stopped.

- **Owner's dev DB (`nrgift_dev`) now has 34 demo purchases** (owner asked 2026-12-20: "30+ demo purchases using existing items"): `ACQ-2026-000002`..`000035`, existing demo items, 2 existing + 3 new suppliers (Fiori Toscani srl, Dolciaria Fiorentina, Pelletteria Rossi & Figli), dates over the last 75 days, authors admin + Staff; states paid 18 / partial 7 / unpaid 7 / voided 2 (+ the old untracked #1), 11 later instalments, 1 voided payment. They added stock lots. Script (real services, rerun-safe uuid5 keys): `.x/.tmp/demo_purchases/seed_dev.py` (git-ignored scratch).

- **UI follow-ups (2026-12-20, late, in ae2c94b):** (1) list pages end at the pager: `.s-page.s-listpage { padding-bottom: 0 }` (the 72 px of every stock page) + `.p-main:has(.p-pager)` 14 px at >= 1024 px; phones keep the bottom-bar room. (2) **Purchase new / edit form redesign** (owner: "user friendly, modern, less scrolling"): sticky header with Save + owner running total (`[data-head-total]`); "Dettagli" card = supplier | date | invoice no. (one row from 768 px), note folded ("Aggiungi una nota"); products card with a column header and one row per product in a wide box (container query `plines` 560 px; phones: name over qty | rate | total), count pill `[data-line-count]`, empty text; payment card beside the products and sticky from 1024 px; type + amount side by side. Files: `templates/portal/purchases/form.html`, `_line.html`, `static/portal/stock.css`, `static/portal/stock.js` (`refreshTotals`: count for everyone, header total, no "≈"), 2 IT msgids. Height with 3 products: phone 1861 -> 1477 px, desktop 1206 -> 860 (one screen). Checks: screenshots 360 / 390 / 768 / 1024 / 1280 light + dark, CHECK_JS 0, 0 console errors; purchase page unit tests 116 passed; e2e purchase form E1-E6 14 passed.

- **Toasts (2026-12-20, late, in ae2c94b):** portal messages no longer sit on top of the page; `templates/portal/base.html` renders them after `<main>` as `ul.p-messages.p-toasts` (bottom right; above the bottom bar on phones / tablets), `portal.js` closes success after 5 s / info 6 s / warning 9 s, errors stay until closed; hover / focus pauses, Esc closes, toasts are hidden before an htmx history save. Login (no nav) keeps the inline messages. New icon `check`. Checked: screenshots 390 / 768 / 1280 light + dark, auto close, CHECK_JS 0; e2e spa_nav + stock E2 12 passed.
- **Purchase page like the form (2026-12-20, late, in ae2c94b):** `templates/portal/purchases/detail.html` rewritten: sticky header with the status pill, total (money viewers) and Edit; Details card of read-only cells (one row from 768 px); Products card with a column header (Product / Qty / Rate / Total) once the box is 520 px wide (container `pdlines`), name over "qty × rate … total" on phones; payment card beside the products and sticky from 1024 px; "More actions" card (new purchase same supplier, Void purchase, edit-until help) and a folded History card at the bottom. CSS block at the end of `static/portal/stock.css` (`.s-pview…`). Test selectors kept (`.s-info`, `li.s-lot`, one `.s-total`, `section.s-paybox`, `a.s-paybtn`, `.s-payitem`). Checked: screenshots 360 / 390 / 768 / 1024 / 1280 light + dark, a 2-line paid purchase and a voided one, CHECK_JS 0, 0 console errors, boosted click from the list (no reload); unit test_purchase_pages + test_purchase_payment_pages 116 passed; e2e E2, E4, E6 rate-up chip 3 passed.
- **Selling price on the purchase form (2026-12-20, late, in ae2c94b):** owner only. Each line has "Sale €" (current `Variant.price`) + hidden `sale_was[]`; adding a product types in the last rate of a lot in the form's IVA mode and the current price (`purchase_line`, `vat=1|0` from the find sheet). Changed prices: `pricing.check_sale_prices` before the save (422 on the line, nothing saved), `pricing.apply_sale_prices` after the purchase transaction (one Variant lock per item, never inside a stock transaction; already = skipped; moved meanwhile = stale, reported; partial failure reported, never raised). A replayed new purchase ("Already saved.") sets no price; a price-only edit saves prices without "Nothing changed.". Form header now has the check icon on Save and the number on edit; line layout rebuilt (`.s-line-top`, container 600 px for the owner's 6 columns). Enter: qty -> rate (selected) -> sale -> find. Notes in `docs/plan-018/plan.md` build notes. Reviewer agent: 4 minor findings, all fixed with tests. Also fixed 2 tests broken by the toasts (`test_catalogue_bulk` messages_of regex, `test_users_pages` `p-toast warning`). Checked: unit apps/stock + apps/portal + apps/catalogue + architecture 2074 passed / 2 failed (the toast tests, fixed: rerun of those + purchase + pricing 216 passed); e2e stock E1-find, E2-E6 14 passed, after the review fixes E2, E3, E5 3 passed; screenshots 360 / 390 / 768 / 1024 / 1280 + dark, CHECK_JS 0, 0 console errors; a real UI save set the price (e2e variant 1103 restored to 10.00).
### Next steps
1. On another PC: `git pull`, then `.venv` + `pip install`, and `python manage.py migrate` on that PC's dev DB (stock 0006 is new since 93c274f). This PC's `nrgift_dev` and the e2e DB are already migrated.
2. Ask the user: deploy ae2c94b to the VPS? Only on an explicit yes: back up the VPS DB, then `migrate` (stock 0006). A full e2e run before the deploy is worth doing once (not run after the last UI work).
3. plan-018 owner items: R13 "nothing paid yet" switch for old purchases; supplier credits lowering the due.
4. Storefront SPA: ON HOLD (owner); only if asked again.
5. Owner items unchanged: Sendcloud / Google / PayPal / SMTP keys, `.env.example` keys (the one failing unit test), replace the weak VPS admin password before go-live.
6. Next plan: plan-009 or plan-010 (user picks).

### Open questions for the user
- Deploy ae2c94b (2026-12-19/20 work, with plan-018 + migration stock 0006) to the VPS?
- plan-018: R13 switch for old purchases? supplier credits lower the due?
- Which plan next: plan-009 Content & live preview or plan-010 Offers?
- Older: shop settings / team page form-age gap; the `late` refund decision; plan-007 Verified / erasure questions; Italian wording.

### How to verify (last real results, this PC)
- **Before the commit ae2c94b (2026-12-21):** `ruff check .` clean; `ruff format --check .` 866 files; `manage.py check` OK (only accounts.W001: no Google keys on this PC); `makemigrations --check` no changes. Unit (full) `.venv/Scripts/python -m pytest apps tests --ignore=tests/e2e -q` -> **6374 passed, 1 failed, 1 skipped** (10 min 25 s, log `.x/.tmp/commit/unit_full.log`); the failure is only `test_env_example_lists_every_settings_key` (owner's `.env.example` keys). mypy, lint-imports and the full e2e were NOT run for this commit.
- **List columns follow-up (2026-12-20, late):** purchase / supplier / i18n / architecture unit tests -> **377 passed**; e2e `test_stock_ui.py` + `test_spa_nav.py -m mobile` -> **134 passed** (log `.x/.tmp/plan018/e2e_list_cols.log`); screenshots list / due / voided at 360 / 390 / 768 / 1024 / 1280 (+ dark 390 / 1280): CHECK_JS 0 problems, 0 console errors; Lighthouse mobile `/portal/purchases/` 84 (first run, right after the e2e load), then **95 / 100** twice; `ruff check` + `ruff format --check` clean. Full unit suite NOT rerun after this follow-up (template / CSS / tests only).
- **plan-018, after the review fixes:** `ruff check .` clean; `ruff format --check .` 865 files; `mypy` 188 files clean; `lint-imports` 5 kept; `makemigrations --check` no changes.
  - Unit (full) -> **6199 passed, 1 failed, 1 skipped** (13 min); the failure is only `test_env_example_lists_every_settings_key` (owner's `.env.example` keys).
  - e2e `tests/e2e/test_stock_ui.py -m mobile` -> **123 passed** (log `.x/.tmp/plan018/e2e_stock2.log`); spa_nav + mobile_layout + portal_shell -> **101 passed** (before the review fixes, which touched no shared JS/CSS).
  - Screenshots `.x/.tmp/plan018/shots/` (`shots.py`): list / Due / new / detail / 4-box detail / pay / payment void at 360 / 390 / 768 / 1280, dark at 390 / 1280: CHECK_JS 0 problems, 0 console errors.
  - Lighthouse mobile (owner, e2e DB): `/portal/purchases/` 94 / 100, `/pay/` 96 / 100, detail 96 / 100.
  - Not run after plan-018: the other e2e files (account, cart, checkout, coupons, orders, paypal, storefront, users...).

#### Older results
- **Static:** `ruff check .` clean; `ruff format --check .` 858 files; `mypy` 186 files clean; `lint-imports` 5 kept.
- **Unit (full):** `.venv/Scripts/python -m pytest apps -q -p no:randomly -p no:cacheprovider` -> **6104 passed, 1 failed, 1 skipped** (18 min); the failure is only `test_env_example_lists_every_settings_key` (owner adds the `.env.example` keys).
- **e2e:** clear rate buckets + cache (and free open NEW orders of the localhost ip key, e2e DB only), then `E2E_OWNER_PASSWORD=... E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python -m pytest tests/e2e/... -m mobile -q -p no:randomly -p no:cacheprovider`.
  - after the final changes: stock_ui + spa_nav + mobile_layout + storefront_ui + users_ui -> **217 passed, 12 skipped, 0 failed** (log `.x/.tmp/purchases_ui/e2e.log`).
  - the files before them (account ... settings) passed in a full run with the static-version change that was stopped at ~88% (0 failures, log `.x/.tmp/menu_check/e2e_full.log`); portal_shell passed too (its 2 scroll cases after the loop fix). A complete full run after the purchases change was NOT done.
  - menu probe `.x/.tmp/menu_check/probe.py`: 180/180 (every group, profile menu, back, collapsed rail, phone sheets after boosted changes); `repro.py old` reproduces the bug with the old sidebar.js.
- **Lighthouse mobile** (owner session, e2e DB): `/portal/purchases/` perf 94 / 93 (first cold run 87) / a11y 100; `/portal/stock/` perf 92 / a11y 100 (`.x/.tmp/purchases_ui/lh_*.json`).
- **Screenshots:** purchases list 360 / 390 / 768 / 1280, light / dark, all layout checks OK: `.x/.tmp/purchases_ui/shots/`.

## 2026-12-18 — plan-011 Coupons committed 93c274f + pushed; dev DB migrated (orders 0008, marketing 0001); VPS runs 93c274f
- Unit 6214 passed (1 known fail); coupon e2e 14 passed; regression 129 passed; Lighthouse `/it/cassa/` 95-99 / 99, `/portal/coupons/` 95-96 / 100. Follow-ups `.x/.ai-suggest-me/plan-011-followups.md`.

## 2026-12-18 — plan-008 Build B part 2 committed 0ea8833 + pushed; dev DB migrated (fulfilment 0002); VPS deployed (68cae5a → 0ea8833)

## 2026-12-18 — plan-008 Build B part 2 (Sendcloud), committed 0ea8833 + pushed, VPS deployed
- B1 Sendcloud v3 adapter, B2 fulfilment labels/webhook/purge, B5 portal label UI; reviewer + security-auditor, 2 fix rounds; unit 5886 passed (1 known fail), e2e 16 passed, Lighthouse 96–97 / 100.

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

## 2026-12-21 (office PC): portal English only (D0012), NOT committed yet
- Owner: no language variant in the portal. `apps/accounts/language.py` `language_of(user)` = "en" for owner/staff, `User.language` for customers; used by PortalLanguageMiddleware, notify(), shop_alerts, accounts mails, ResetPasswordForm (staff link mail).
- Anonymous /accounts/: session `nr_lang` -> that; else /accounts/login/ English, other pages browser language.
- Removed portal:set_language (view/url/service), language buttons (profile menu, More sheet), Users form Language field (new staff = "en").
- stock.css: `.s-reorder a, .s-hint a` min 44x44 (English "Edit" was 29 px wide).
- Checks: ruff/format/mypy/lint-imports/makemigrations clean; unit 6390 passed + 1 known fail (env_example); e2e portal files -m mobile all pass (248 + rerun 130 + 50).
