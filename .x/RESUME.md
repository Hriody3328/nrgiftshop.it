# Resume
_Last updated: 2026-12-23 (home PC). **plan-021 is committed (`9a80c03`), pushed and DEPLOYED to the VPS (owner 2026-12-22: "deploy with update db" → the VPS DB was replaced with a copy of this PC's dev DB, see `.x/.memory/vps.md`). After it: the supplier pages redesign (owner request), COMMITTED locally in the commit after `9a80c03`; NOT pushed, NOT deployed.**_

## Uncommitted (2026-12-23): product pages design pass (templates + CSS only, no backend)
- Owner: "/portal/products/ and the related pages: design only, no backend". New `static/portal/products.css` (loaded by list, edit/new, variant, history, bulk price):
  - Variant page (`products/variant.html`): edit-page header (SKU, product name under it, Active pill), full width; Variant + Price and stock cards left, Photo + Status right from 1024 px; native selects get a chevron; one Save (sticky bar) + Cancel.
  - History (`products/history.html`): timeline grouped by day (initial of who, what, time · who), Newer / Older with arrows.
  - Change prices (`products/bulk_price.html`): How to change card left (sticky) | Preview right with a header row, old price struck -> new bold, "none" instead of "- -> -", Confirm inside the card; empty preview explains what will show.
  - Product edit / new (`edit.html` header class `p-prodhead`): on phones the name gets its own row (was cut to "Z...").
  - List (`cells/name.html`): phone card shows price first, then category; status pills on their own line; the Stock cell is a strip under the text (was floating right and squeezing the name).
  - Delete page unchanged.
- Verified: unit catalogue (products, bulk, shell, permissions, forms) + spa shell 379 passed, 1 skipped; e2e `test_catalogue_forms_ui` 8 passed, `test_catalogue_layout` 21 passed, `test_spa_nav` + `test_portal_shell` 36 passed + 1 timeout at the first page load of `test_phone_list_loads_more_while_scrolling[table]` (server busy), which passed alone (2 passed); `.x/.tmp/adj/pr_ui.py` 360/390/768/1280 (+ dark at 390/1280), 8 pages: 0 FAILS (no h-scroll, taps >= 44 px on touch, no console errors). Lighthouse not run.

## Uncommitted (2026-12-23): coupon list redesign (like the supplier / purchase lists)
- Owner: "/portal/coupons/ design thik koro". The list now uses the shared list design of `stock.css`:
  - Cards on top: "Discount given" (sum of consumed uses, `selectors.discount_given_total`) + one card per status filter (All / Active / Scheduled / Paused / Expired / Used up) with its count for the current search (`selectors.coupon_status_counts`, ONE query, mirrors `_filter_status`; a test keeps them equal). Phones: 2 rows of 4.
  - `s-toolbar` search (same hx live search); table with header from 768 px: kind icon | code (dashed "ticket" chip, Personal tag) + name | discount (valid under it until 1280) | valid (own column >= 1280) | uses with a `<progress>` bar | given | status; owner "..." menu (icons; the last rows open upwards; not clipped by the table).
  - Phones: card with icon / code / status / discount and a strip Valid / Uses / Discount given.
  - Status colours on the icon, pill, bar and card: active green, scheduled blue, paused amber, expired grey, used up purple (light + dark). New icon `pause` in `partials/icon.html`.
  - Files: `apps/marketing/selectors.py`, `apps/portal/marketing/views.py` (`cards`, `given`, `kind_icon`), `templates/portal/coupons/list.html`, `_rows.html`, `static/portal/marketing.css` (old list rules replaced; `.cp-page` kept for detail/form), `apps/portal/tests/test_coupon_pages.py` (1 new test, 3 updated).
- Verified: ruff, format, mypy 195, lint-imports 5; `apps/marketing` + spa shell + coupon pages 245 passed; e2e `test_coupon_portal_ui` (mobile) 3 passed; `.x/.tmp/adj/cp_ui.py` 360/390/768/1280 light + dark: 0 FAILS (no h-scroll, taps >= 44 px on touch, no overlaps, open menu visible, no console errors); `cp_spa.py`: card filter, live search and row click with no reload (`__spa`), no console errors. Demo coupons ZZ* seeded only in the e2e DB. Lighthouse not run.
- The owner's :8000 server needs a restart (Python changed).

## Uncommitted (2026-12-23): purchase / return History says what changed, old -> new
- Owner: "in the purchase / purchase return history I want exactly what I changed (a line's rate, qty, a deleted line, a header field); what I did not change need not show". The log rows already held old/new values; only the page showed "Changed: supplier" / "Lines changed: 2". Now:
  - `apps/stock/selectors/purchases.py` `HistoryRefs` + `history_refs(rows)`: supplier names, purchase lines, variant rows for the ids in the log rows (<= 3 queries, 0 when none).
  - `apps/portal/stock/texts.py` `HistoryNames`, `history_items` / `return_history_items` (replace `history_lines` / `return_history_lines`): items {kind, what, sub, parts[{label, old, new}], text}: Supplier / Date / Bill total old -> new; a line "Rosa NR-.. Qty 3 -> 7 Rate €5.00 -> €6.50"; Added / Removed line with pcs and rate; a return's Returned lines; credit moved to supplier credit; old rows and unknown ids still read. `present.history_names(refs)`.
  - `templates/portal/stock/_history.html` (both detail pages), styles `.s-hc*` in `static/portal/stock.css` (old value struck out, new bold, Added green / Removed + Returned red tags, dark mode).
  - Invoice no. and note stay "changed" without values: plan-004 S7 (free text never in the append-only log). Ask the owner if they want the values (it reverses S7).
  - Also: singular "Created with 1 line" / "Voided: 1 line" / "1 pc".
  - Owner: "history in desc order": `selectors.history` / `return_history` now newest first (`-at, -id`); tests updated (206 passed).
- Verified: ruff, format, mypy 195, lint-imports 5, makemigrations none; full unit suite 6790 passed, 1 skipped, 1 failed (the known `test_env_example_lists_every_settings_key`, .env.example keys, open task); purchase + return page tests 152 passed (4 new); e2e `test_purchase_returns_ui` 33 passed, `test_stock_ui -k "purchase or detail or edit or void or layout"` 113 passed; browser edit through the form (`.x/.tmp/adj/hist_ui.py`, `ret_ui.py`): rows as expected at 360/390/1280, light + dark, no h-scroll, no console errors.

## Uncommitted (2026-12-23): login brand panel on every desktop
- Owner: "login: mobile only the login part, desktop the side panel". It was width-only (panel from 1024 px), so a laptop at 125-150 % scaling or a half-screen window showed the phone layout. Now `static/portal/portal.css` auth block: `(min-width: 1024px), (min-width: 768px) and (hover: hover) and (pointer: fine)`; 768-1023 desktop gets a slimmer panel and card. Phones, touch tablets below 1024 and desktop windows below 768 keep just the form.
- Verified on :8000 with `.x/.tmp/adj/login2.py`: 11 cases (phones 360/390/844 landscape, tablet 768 / 1024, desktop 700/768/900/1024/1280/1920): 0 FAILS (panel as expected, no h-scroll, taps >= 36 px desktop / 44 px touch, no console errors). Lighthouse not run (phone layout unchanged).

## Uncommitted (2026-12-23): adjustments checked + item-wise stock
- Owner: "/portal/adjustments/: does it work? the item-wise stock must show too". Checked: count / add / remove, reserved units kept, more than free refused, stale 409 (e2e e7 + 8 more passed before the change).
- Added: the product picker (`/portal/stock/pick/`, adjustments + damaged) shows each variant's on hand (+ "N reserved"; 0 in red), chips carry the count (`apps/stock/selectors/stock.py` `stock_counts`, `views_adjust.stock_pick`, `stock/_pick.html`); each adjustment row shows "Stock now N" (`selectors/adjustments.py` `on_hand_now`, `adjustments/_rows.html`).
- Fixed: mode buttons one row of three (the 4th slot was left from "return to supplier"); the Reason select was 52 px beside 30 px inputs on a desktop -> adjust/damaged fields 38 px on a desktop mouse, 48 px on touch; empty-list text no longer offers "return to a supplier".
- Verified: ruff, format, mypy 195, lint-imports 5, makemigrations none; unit adjustment + damaged 67 passed (2 new tests), `apps/stock/tests` + stock pages + spa shell 887 passed; e2e `test_stock_ui -k "adjust or pick or damaged or e8 or e9 or english"` 40 passed; `.x/.tmp/adj/check.py` 360/390/768/1280: 0 FAILS (no h-scroll, 44 px taps, no reload, no console errors). Lighthouse not run.

## Uncommitted (2026-12-22 late): server-loaded supplier dropdown + one Save on the supplier page
- Owner: "/portal/purchase-returns/new/ and /portal/purchases/new/: supplier dropdown searchable, 20 at a time; scroll down the next 20, scroll up the previous". Done:
  - JSON endpoints `portal:purchase_supplier_options` (`/portal/purchases/suppliers/`, owner + staff) and `portal:purchase_return_supplier_options` (`/portal/purchase-returns/suppliers/`, owner): `?q=&page=&keep=` -> `{results:[{id,name}], page, pages, per_page, total}` (`apps/portal/stock/pager.py` `option_page`, 20 a page).
  - Selectors `supplier_options` / `supplier_option` (purchases; replace `supplier_choices_keeping`), `return_supplier_options` / `return_supplier_option` (returns; replace `return_suppliers_keeping`). Same rules as before: active + an edit's inactive supplier with purchases; returnable stock + the chosen one.
  - Templates render only the empty option + the chosen supplier (`data-combo-src`, `data-combo-keep`). `static/portal/combo.js` `buildRemote`: server search (debounced, first key at once), page cache per text, DOM window of 3 pages (drop/prepend keep the scroll position), keys across pages, Enter before the answer picks the typed text's first match, Tab after typing picks later, failed request -> tap-to-retry row. Body labels `data-label-loading`, `data-label-load-failed`.
  - Supplier page / new supplier: the header Save is gone (the form's own Save changes / Save supplier is the only one); header keeps its height in edit mode.
- Verified: ruff, format, mypy 195, lint-imports 5, makemigrations none, node --check; unit (purchase, return, supplier, credit, spa, returns selectors) 248 passed; full `apps/portal/tests` + `apps/stock/tests` 2398 passed, 1 skipped; e2e `test_stock_ui` 121 passed (new `test_e4c_supplier_dropdown_loads_20_at_a_time`, 360 + 1280), `test_purchase_returns_ui` 33, `test_supplier_pay_ui` 43, `test_spa_nav` (2 changed tests) passed. Reviewer agent: 1 major (Enter after opening without typing re-searched the shown name) + 3 minor (failed first page, fill loop guard, Tab after fast typing) -> all fixed and re-verified; 1 noted (return form: the browser "required" hint is gone, the server still refuses). Scripts: `.x/.tmp/combo/`.
- Not done: Lighthouse (the page layout did not change). Next: commit / push / deploy only when the owner asks.

## Committed locally after `f82b973` (2026-12-22, not pushed / not deployed): back arrow trail, supplier view/edit, full width
- Owner: "back from a purchase / return / ledger / pay / new purchase opened from the supplier page must return to the last page; from a list back to the list" → new `static/portal/back.js` (loaded by `templates/portal/base.html`, body `data-label-back`): per-tab trail in sessionStorage `nr.back`; every `a.p-back[aria-label]` and `a[data-back]` (Cancel on suppliers/pay, suppliers/refund, purchases/pay, suppliers/new) points at the previous page; a page left by sending its form is skipped; browser back/forward keeps it; scroll comes back; a same-URL push becomes a replace (no duplicate history entry after a save); login page clears; a normal load more than 15 s after leaving the portal starts a new trail. Server href stays the fallback (new tab, direct link).
- Owner: "supplier page shows the data, Edit at the top enables editing" → `suppliers/form.html` view mode (`dl.s-supinfo`, tel:/mailto: links), `[data-sup-edit]` toggles `is-editing` (`static/portal/stock.js` `__nrSupEdit`); Save / "Nothing changed" now redirect to the supplier page (was the list); a 422/409 comes back open (`editing = form.is_bound`).
- Owner: "fix the screen size of /suppliers/<id>/ and /pay/" → full width for supplier page (also /new/), pay, ledger; ≥1440 wider side column, Recent purchases | Payments side by side; staff ≥1280 Details | Recent purchases. CSS block at the end of `static/portal/stock.css`.
- Verified 2026-12-22: ruff, format, mypy 195, lint-imports 5, makemigrations none, node --check; `apps/portal/tests` 1558 passed 1 skipped; e2e supplier_pay 43/43 (new `test_back_arrow_goes_to_the_page_it_came_from` 390 + 1280), refund 37/37, returns 33/33, spa 11/11, stock 120/120, coupon flow4, portal_shell pager; layout (owner + staff, view + edit, 360–1920, light + dark) 0 problems; Lighthouse mobile supplier 90/100, pay 90/100. Reviewer agent: 4 minor findings, 3 fixed (redirect+hard load keeps the form "sent", same-URL push → replace, stale trail after a while away), 1 kept by design (new supplier page full width, owner wants full-width forms). Scripts: `.x/.tmp/supview/`.

## Same commit: full-width edit pages + New supplier dialog
- Owner: "purchase entry/update forms must use the full screen like the list; the top bar padding is too big, make it like the list page". Done in `static/portal/stock.css` (end, "Stock edit pages: the top bar is as slim as a list header"): the `.p-edithead.s-head` bar of 13 stock edit pages is slim and sticky; `.s-page.s-purchase { max-width: none }`. The other forms (supplier page, pay, returns, adjustments …) still stop at 1100 px, refund at 820 px: ask the owner whether they want full width too.
- Owner: "New supplier is a small form, open it in a modal". The list holds `templates/portal/suppliers/_new_dialog.html` (opened by `a[data-dialog="supplier-new"]`, generic `__nrStockDialog`); the form posts `in_dialog=1` via htmx; errors come back as the open dialog (422, `is-again`, autofocus); a save answers 204 + `HX-Location` to the list (toast, no reload). `/portal/suppliers/new/` still works as a page (no JS, direct link). View: `apps/portal/stock/views_suppliers.py` `_dialog_form` / `_in_dialog`.
- Verified: ruff, format, mypy 195, lint-imports 5, makemigrations none, node --check; `apps/portal/tests` 1554 passed 1 skipped; e2e `test_stock_ui.py` 120 passed (new `test_e4b_new_supplier_dialog_on_the_list`), `test_spa_nav.py` 11 passed; layout list+dialog and /new/ at 360/390/768/1280 light+dark: 0 problems. Scripts in `.x/.tmp/supui/` (`dialog.py`, `dlg_layout.py`) and `.x/.tmp/pwide/`.
- Next: push + deploy only on request (no migration).

## Supplier pages redesign (2026-12-22 night, committed as `f82b973`, not pushed / not deployed)
- Owner asked: "/portal/suppliers/ list and related pages: design like the last pages (purchases), modern"; then "/suppliers/<id>/pay/ and /suppliers/new/: sondor modern".
- List `/portal/suppliers/`: filter cards (All / Due / Credit / This month / Inactive, `?show=`; old `?inactive=1` = only inactive), owner "Owed to suppliers" card, table from 768 px, phone cards, avatar initials, due rows tinted. Selector `supplier_balances_with_cost` (2 queries), `supplier_list` / `supplier_flags` (search name/phone/email/VAT).
- Supplier page: header Due / Credit pills; from 1024 px two columns, sticky Balance card (tiles, Pay supplier, Record refund / New return / Ledger / New purchase) + Status; Details with icon fields; Recent purchases with date badge.
- Pay page: purchases left, sticky Payment card right (bar inside); big € amount + "Pay all €X" chip (`static/portal/supplier-pay.js` `[data-spay-all]`); payment type tiles with icons (`suppliers/_pay_method.html`, also on the refund page); date badges in rows.
- New supplier: narrow page, intro badge with live initials (`static/portal/stock.js` `__nrSupInitials`), icon fields (`suppliers/_ifield.html`), Cancel / Save supplier at the foot. New icons: phone, mail, bank, hash, dots, cheque.
- Verified: ruff / format / mypy 195 / lint-imports 5 / makemigrations no changes / node --check; portal supplier unit tests 409 passed (+ the 1697 portal + supplier run by the implementer); e2e pay 41/41, refund 37/37, spa 11/11, stock 119/119 (one selector `li.s-srow` → `li.s-suprow` updated), stock -k supplier 17/17; layout checks 360/390/768/1280 light + dark (owner + staff, staff sees no €): 0 problems; Lighthouse mobile list 92/100, supplier page 92/100, pay 90/100, new 92/100, refund 92/100. Scripts and shots in `.x/.tmp/supui/`.
- Next: push + deploy when the owner says so (no migration in this work).

## Current goal
plan-021 Purchase returns + supplier refunds (`docs/plan-021/plan.md`; read "Build map" §0–§8 and "Build notes (2026-12-22, home PC)" at the end). Next: the owner's choice of the next plan (ROADMAP) and the open decisions below.

## Where it stopped (2026-12-22 evening)
- **Committed in the commit right after `4e4d40d` (see `git log`)** (all verified, see below; the tree is clean):
  - plan-021 R1a – R4b + fix round 1: migrations `stock 0011_purchase_return`, `0012_return_guards`; services `returns.py`, `refunds.py`; selectors `returns.py` (+ ledger / purchases / supplier_payments changes); pages `/portal/purchase-returns/` (list, new, lots sheet, line, detail, void), `/portal/suppliers/<id>/refund/` + refund void, supplier page (Record refund, New return, history), purchase page ("Returned: n pcs", RET links for the owner), ledger ("Owed (+)" / "Paid / returned (−)", return and refund rows, CSV). Menu "Purchase returns" under Stock (owner only).
  - R2: the old "Return to supplier" paths (adjustment supplier mode, damaged → supplier) are removed.
  - Owner UI requests of the day: the Confirm purchase dialog opens in place (`#confirm-sheet`, `static/portal/stock.js` `__nrStockDialog`); the purchases list shows a green lock on confirmed rows.
- **This PC's dev DB `nrgift_dev` and the e2e DB are migrated to stock 0012.** The user's server on port 8000 runs the old code until it is restarted.
- **e2e server on port 8001:** stopped at the end.

## Next steps
1. Done 2026-12-22: pushed and deployed `9a80c03` (VPS logins are now the dev logins; replace the weak owner password before go-live).
2. Next plan: ask the owner (ROADMAP order).
3. Owner decisions waiting in `.x/.ai-suggest-me/`: `2026-12-22-return-credit-total-confirm.md` (confirm a typed credit far above the goods), `2026-12-22-apply-credit-to-due.md` (use credit on existing dues), `2026-12-22-plan020-staff-credit-probe.md`.
4. On another PC after a push: `git pull`, `pip install`, `python manage.py migrate` (stock 0008 – 0012 are new).

## Open questions for the user
- Which plan next?
- The three suggestion files above.
- Older: plan-018 R13 switch for old purchases; `.env.example` keys (the one failing unit test); Sendcloud / Google / PayPal / SMTP keys; Italian wording.

## How to verify (last real results, 2026-12-22 evening, this PC)
- Static: `ruff check .` clean; `ruff format --check` clean; `mypy` 195 files clean; `lint-imports` 5 kept / 0 broken; `makemigrations --check` no changes; `node --check static/portal/stock.js` ok.
- Unit (3 parallel parts, separate `TEST_DB_NAME`): `apps/stock` **830 passed**; `apps/portal` **1540 passed, 1 skipped**; the rest (`apps tests --ignore=apps/stock --ignore=apps/portal --ignore=tests/e2e`) **4539 passed, 1 failed** = only `test_env_example_lists_every_settings_key`. Logs `.x/.tmp/plan021/u*.log`. After that only the return page tests were rerun for a copy change: 47 passed.
- e2e (server `PYTHONPATH=".x/.tmp;." DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python manage.py runserver 8001 --noreload`; restart it after Python or template edits; run files ONE AT A TIME): `test_purchase_returns_ui` 33/33, `test_supplier_refund_ui` 37/37, `test_supplier_pay_ui` 41/41, `test_stock_ui` 119/119, `test_spa_nav` 11/11.
- UI: ui-verifier 15 pages × 360 / 390 / 768 / 1280 (+ dark): 0 problems; Lighthouse mobile returns list 92 / 100, new return 92 / 100, refund 93 / 100. Scripts and shots in `.x/.tmp/plan021/ui/`.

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
