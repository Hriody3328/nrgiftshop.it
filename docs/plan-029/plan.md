# Plan 029: Product stock ledger and price change report
Status: planned (**v1.1**, adversarial review 1 written in). **Packages A to D built 2026-12-28** (see Build notes; not deployed) · Created: 2026-12-28 · Requirement: owner 2026-12-28 (chat), BRD [05-reports](../BRD/05-reports.md) R11

## 1. Requirement
Owner's words, in short:
- **Price changes.** Every change of a selling price is listed with product, date and who. It says where it came from: the product page, or a purchase ("change from: purchase").
- **Stock ledger.** For a product and a date range: opening stock, then sales, purchases, returns and adjustments, then the balance. A sale takes away, a sales return adds, a purchase adds, a purchase return takes away, an adjustment does either. The rate may be shown on each row.
- **Filters:** transaction, customer / supplier, transaction type.

Not in this plan: profit (R5), rate change impact (R6), purchase rate history (R9), the other plan-014 reports.

## 2. Acceptance criteria
| # | Criterion |
|---|---|
| AC1 | Every new `catalogue.price_changed` row says its source: product page, purchase (id and number), bulk price, stock card, copy of a product, or system. A new code path cannot forget it (required argument on every service that takes a price). |
| AC2 | Rows written before this plan stay as they are. The report shows them as "Bulk price" when `bulk` is true, else "Not recorded". Nothing is guessed. |
| AC3 | Price report: newest first; product, variant, old price → new price, compare-at change, source (a purchase number is a link), who, when. Filters: dates, product, source, person. |
| AC4 | Stock ledger for one product or one variant and a range: with no row filter, opening + in − out = closing on every page, in the PDF and in Excel. |
| AC5 | With no end date, closing equals `VariantStock.on_hand` (summed over the variants for a product). |
| AC6 | A type, transaction or party filter hides rows but never changes the balance shown on the rows that stay. Opening and closing stay and are labelled "all movements"; In / Out say "of the rows shown"; there is no brought-forward line, and a note says "hidden rows also change the balance". Same in the PDF and Excel. |
| AC7 | Without a product, a transaction, party or type filter lists rows across products, with no balance, opening or closing. |
| AC8 | A staff response (page, document, PDF, Excel) holds no purchase cost, note, purchase return number or link to an owner-only page, and a filter on such a number answers like an unknown number. |
| AC9 | Both work at 360 px without horizontal scroll of the page, after a boosted click and on a direct load; PDF and Excel through the plan-025 viewer. |
| AC10 | The editor's Price card shows the last price change in one line; a dialog shows the last 10 (owner only). |
| AC11 | Every ledger row says who booked it ("System" when nobody) and, for an adjustment, the reason (BRD R11 "who and why"). |

## 3. What exists (checked in the code at `72884c9`)
- `catalogue/services/prices.py:114 set_variant_price` is the only writer of `Variant.price`. It logs `variant_id, sku, old, new, compare_at_old, compare_at_new, bulk`. Callers: `variants.py:177` (add), `variants.py:220` (update), `bulk.py:223`, `stock/services/pricing.py:45` (stock card) and `:161` (purchase form). `create_product` (`products.py:157`) and `generate_variants` reach it through `add_variant`; the seed calls `create_product`.
- The purchase form sets sale prices **after** the purchase commits in the helper `_apply_sales` (`views_purchases.py:222`, called at `:508`, `:900`, `:912`), one variant per transaction. That stays.
- `ActivityLog` is append-only (trigger). Old rows cannot be back-filled, which is why package A should go live early. The release copies the catalogue without its log (plan-015 §4), so production starts with prices that have no history; with A in the release it never gets a "Not recorded" row.
- `StockMovement` is append-only: `on_hand_delta`, `damaged_delta`, `lot`, links to the purchase line, purchase return line, order line and customer return line, `batch`, `user`, `at`. Index `(variant, at desc)`.
- One action can write several rows: a sale that takes from two lots is two `sale_out` rows with one `batch`.
- A sale is booked when the order is **delivered** (or sold at the counter), not when it is placed. Until then the units are only reserved.
- `purchase_fix` is used for a corrected quantity and for a voided line or purchase. A corrected unit cost changes `StockLot.unit_cost` in place and writes no movement.
- Pattern to follow: `stock/selectors/supplier_ledger.py` (raw SQL, opening, running balance, pages), `portal/stock/ledger_report.py` (presenter + sheet), `views_supplier_ledger.py` (viewer, doc, PDF, Excel), `portal/reports/http.py`, `core/xlsx_export.py`.

## 4. Design

### 4.1 Price source (package A)
In `apps/catalogue/services/prices.py`:
```python
@dataclass(frozen=True)
class PriceSource:
    kind: str  # one of PRICE_SOURCES
    ref_id: int | None = None
    ref: str = ""  # the document number as shown to people
```
- `PRICE_SOURCES = product, purchase, bulk, stock_card, copy, system`. A purchase source must have both `ref_id` and `ref`; the others have neither (ValueError).
- `set_variant_price(..., source: PriceSource)` is **required, keyword only**. It adds `"source": {"kind", "ref_id", "ref"}` to `data`. The key `bulk` stays: readers and tests use it.
- `add_variant` and `update_variant` also **require** `source` (a named keyword, so it never lands in `**changes`). No default there: a default would log a forgotten caller as "product page".
- The product-page entry points pass `product` themselves: `update_product_and_variant`, `generate_variants`, the variant views. `create_product` takes `source: PriceSource = PRODUCT_PAGE` (a named parameter, not one of `**fields`); the seed passes `system`. `duplicate_product` passes `copy`, bulk passes `bulk`.
- `apply_suggested_price` passes `stock_card`. `apply_sale_prices(items, *, actor, purchase_id, purchase_number)` passes `purchase`, through `_apply_sales(..., purchase_id, purchase_number)`. On the edit paths the values come from the loaded `header`: at `:900` the service raised, so there is no returned purchase. A price typed on a purchase that itself did not change (`NothingChangedError`) still counts as that purchase.
- Catalogue never imports stock: it stores the number it was given.
- `describe_activity` (product history) and the activity log label add "· from purchase ACQ-…" and so on. An unknown kind prints nothing.
- No migration: `data` is JSON.

**Build notes (2026-12-28).** Constants `FROM_PRODUCT`, `FROM_BULK`, `FROM_STOCK_CARD`, `FROM_COPY`, `FROM_SYSTEM`; the parameter of `create_product` is `price_source`. The activity log needed no change: `labels.py` prints what `describe_activity` returns. A system source prints nothing. Code review: no blocker or major, 2 minors fixed.

### 4.2 Stock ledger read (package B)
New `apps/stock/selectors/stock_ledger.py`:
```python
def ledger(scope: Scope, f: Filters, *, page: int, per_page: int, newest: int | None = None) -> StockLedger
def ledger_with_cost(...)  # owner: the same rows plus unit cost and note
```
- **Raw SQL with CTEs, like the supplier ledger.** Not the ORM: Django puts a filter on a normal column inside the window's query, so a type filter would change the running balance (AC6).
  1. `grouped`, over all movements of the chosen variant(s): one row per `(batch, kind, variant, order line, purchase line, purchase return line, customer return line, reason)`, so a sale from two lots is one row. Position = the smallest `(at, id)`.
  2. `running` = window sum over that position.
  3. `opening` = the sum of the groups before the start; the range is cut **on groups**, so two lots booked on both sides of midnight stay one row.
  4. Only now the type / transaction / party filters, then the page.
- **The date is the booking time** (`at`, Europe/Rome days, end day included). A purchase entered today with last week's date moves the stock today, which is when the balance changed. When the document date differs, the row shows "dated 21/12" under the number.
- **Balance = sellable stock on hand.** Reserved units are still in it; the page says so and shows the reserved count when there is no end date. Damaged units have their own column and never enter the balance.
- Product with several variants: one ledger with a Variant column and the product's balance; chips narrow it to one variant.

| Type (filter) | Kinds | Effect | Party | Transaction | Rate |
|---|---|---|---|---|---|
| Purchase | purchase_in, purchase_fix | + / correction ± | supplier | ACQ | lot cost (owner) |
| Sale | sale_out | − | customer | NR | `unit_price` |
| Sales return | customer_return, return_damaged | + / damaged only | customer | RES | `unit_price` |
| Purchase return | supplier_return, return_void | − / + ; an old credit from damaged stock: damaged only | supplier (old rows: `supplier_credit.supplier`) | return number, owner only (old rows: none) | `purchase_return_line.unit_cost`, else lot / damaged lot (owner) |
| Adjustment | adjust_in, adjust_out | ± | none | reason | lot cost (owner) |
| Damaged | damaged_in, write_off, repair_in | − / 0 / + | none | reason | `damaged_lot.unit_cost` (owner) |

- **Rate.** The sale rate is the unit price after an offer, before a coupon; the column note says so. A row over lots with different costs shows the weighted average with "avg", but only when they share one IVA mode; else "mixed IVA". The IVA mode is always shown. A lot's cost is the **current** one, so a corrected purchase rate shows corrected; a purchase return keeps the rate frozen on its own line.
- **Old supplier credits** without a return line are "Purchase return" here, while the Adjustments page counts the sellable ones as adjustments. On purpose: the owner asked for them by transaction type.
- **Party text:** supplier name; for orders the same fallback as `portal/orders/present.py customer_label` (typed name, account name or email, order email, "Walk-in customer" for a store sale). An `@erased.invalid` address counts as no name. The party filter searches exactly what is displayed, case-insensitive, `%` and `_` escaped.
- **Transaction filter:** the start of the number: ACQ, NR, RES, and for the owner purchase returns. **The staff query neither selects nor searches the purchase return number.**
- **By:** the user's name as in today's movement list, "System" when null.

### 4.3 Price report read (package C)
New `apps/catalogue/price_history.py` (reads only): `price_changes(filters)` and `last_changes(product_id, limit=10)` over `ActivityLog(action=price_changed)`.
- Names come from the current product and variant by id, in one query per page. A deleted variant shows its logged SKU.
- Nothing logged: "No price change recorded".
- Index used: `(action, at)`; with a product, `(object_type, object_id)`.

### 4.4 Pages
| Page | URL | Who |
|---|---|---|
| Stock ledger | `/portal/reports/stock-ledger/` + `doc/`, `pdf/`, `xlsx/` | owner and staff (staff without cost) |
| Price changes | `/portal/reports/price-changes/` + `doc/`, `pdf/`, `xlsx/` | owner |
| Last 10 changes | `/portal/products/<id>/prices/` (dialog; a normal page on a direct load) | owner |

- **The pages render their rows as normal portal HTML**, with links, filters and pager. The plan-025 document sits in a sandboxed frame that allows no navigation (`viewer.html:27`, `reports/http.py:66`), so it cannot hold working links and the sandbox is not loosened.
- `doc/`, `pdf/` and `xlsx/` are link-free, use the same presenter data and open in the existing report modal (`report_link`, `_modal_link.html`) with the page's filters.
- Menu: two items in the Reports group. The stock card's "All movements" gets a "Ledger" link with the variant filled in; the product menu gets "Price changes" (owner).
- Default range: this month. Quick chips: Today, 7 days, This month; plus from / to. A reversed range is an error under the field.
- With nothing chosen the ledger shows the product search and the hint "Choose a product, or a transaction, customer or supplier".
- **Phone (360 px):** filters behind one "Filters" button with the active ones as chips. Cards, not a table: type and number, then party and time, In / Out on the right, balance under it. Opening and closing are bars above and below. Tap targets ≥ 44 px.
- **From 768 px:** a table with Date, Type, Transaction, Party, Rate, In, Out, Damaged, Balance, By. PDF is A4 landscape.
- Limits to measure before they are fixed (this table is wider than the supplier ledger, and gunicorn stops at 30 s): PDF limit 500 rows, newest first in the cut, with "balance brought forward" and a visible note, as in the supplier ledger. Excel has every row of the range up to 50 000; above that the page asks for a shorter range.
- English only (D0012). No script in a page block; links and forms inside swap targets follow D0011.

## 5. Work packages
| WP | Files | When |
|---|---|---|
| **A Source of a price change** | `catalogue/services/{prices,variants,bulk,products}.py`, `catalogue/seed/loader.py`, `stock/services/pricing.py`, `portal/stock/views_purchases.py`, `portal/catalogue/views/parts.py` (and any other view that calls the two variant services), `portal/catalogue/tables.py`, `portal/activity/labels.py`. Tests with direct calls: catalogue `test_public_selectors`, `test_selectors`, `test_services_{bulk,options,prices,products}`; portal `test_catalogue_{bulk,products}`; stock `test_rates`, `test_pricing` | **Before release 1:** on `main` with a green full suite **before the Wed 30 test procedure starts**; if it misses that, after the release. Needs the owner's OK as an extra item in plan-015 §3 C |
| **B Stock ledger** | new `stock/selectors/stock_ledger.py`, `portal/stock/{stock_ledger_report,views_stock_ledger}.py`, templates `portal/stock/{ledger,_ledger_rows}.html`, `portal/reports/docs/stock_ledger.html`; `portal/stock/urls.py`, `portal/menu.py`, stock card link, `static/portal/stock.css`, mypy `files` in `pyproject.toml` | after the release |
| **C Price report** | new `catalogue/price_history.py`, `portal/catalogue/{price_report.py,views/price_report.py}`, templates (page, rows, document), urls, menu, mypy `files` | after B (same menu file and viewer parts) |
| **D Editor line + dialog** | `templates/portal/products/edit.html`, `_prices_modal.html`, `views/products.py`, `static/portal/{catalogue.js,products.css}` | after C |

**Order with plan-027.** B, C and D add routes and guards. They are built either before plan-027 Phase 0 freezes the parity baseline, or after Phase 1, never in between. A and B to D make the G-pre baselines stale: after the last plan-029 package and before Phase 0, re-run the inventory generator, the route count and the test baselines and log them in `docs/plan-027/gates.md`.

Keys after plan-027 (added to `capabilities.md`): ledger page `stock.view`; customer name `orders.view`; supplier name `suppliers.view`; return number `purchase_returns.view`; cost and note `costs.view`; price report and dialog `products.history`. A column whose key is missing is neither selected, shown nor searched.

### Build notes (B to D, 2026-12-28)
- The owner asked for B to D now, on `main` (no separate branch), instead of after the release.
- The transaction filter is "contains", not "start of": people type the last digits.
- Export caps, measured on 100 000 movements: ledger page 1.1 s for a product with 30 000 rows; a PDF of 500 rows took 16 s, so the PDF holds the newest **250** rows; Excel holds up to **10 000** (above that the page asks for a shorter period).
- The table becomes cards by container width (under 700 px of room), "By" stands under the date.
- Paths: `/portal/reports/stock-ledger/`, `/portal/reports/price-changes/` with `doc/`, `.pdf`, `.xlsx`; the quick ranges and date checks are shared in `portal/reports/ranges.py`.
- Review of the diff: 3 minors, all fixed (IVA label of equal costs, variant name on the editor line, product lookups moved to selectors). Security audit: nothing found; idea kept: one Excel export at a time, like the PDF lock.
- **Redesign (owner, same day: "aro modern", nicer filters, a good-looking PDF and Excel).** Page: `static/portal/reports-data.css` (`.rx-*`) with the partials `portal/reports/_data_{head,period,fields}.html`: period bar, filter card with icons, coloured type chips, key figures, table that becomes cards. PDF: the `.r-data` look in `report-doc.css` (also on the supplier ledger and Tax Free documents). Excel: `Head` block with logo and key figures, red heading row, striped rows, A4 print setup in `core/xlsx_export.py`, so every Excel export has it. Checked in real Excel and as rendered PDF pages.

## 6. Data and migrations
None planned. If the measured ledger (§8) is slow, one index is added in its own migration and the plan is updated first.

## 7. Risks
| Risk | Answer |
|---|---|
| A filter changes the balance | The filter sits outside the window CTE; AC6 test compares each filtered row with the same row unfiltered |
| Cost reaches staff | Two selectors, as today; the staff one never selects cost or note. A test scans the staff page, doc, PDF input and Excel for a sentinel cost |
| Package A breaks a price path just before the release | Required argument, so a forgotten caller fails with a TypeError; mypy covers the services only, so the suite must run every view path; no migration; full suite before the commit |
| The owner reads a backdated purchase as missing | "dated …" on the row, and the note under the filters |
| A long range is slow | SQL paging, caps above, `EXPLAIN` on 100 000 movements |
| Customer names in exports | Same people as the order list today; names are read live, so an erased customer is gone from new exports |

## 8. Verification
- **A:** one test per source through the real entry point (product form, variant dialog, purchase new, purchase edit, purchase edit with only a price, bulk, stock card, duplicate, seed); the logged purchase number equals the saved one; a refused or stale price logs nothing; old rows without `source` still render.
- **B:** a world with every one of the 12 kinds plus both old supplier-credit forms, checked row by row, cost and IVA mode included; a two-lot sale on both sides of midnight; opening / closing across month and daylight-saving borders; two lots in one sale; void of a purchase and of a purchase return; damaged return; closing = `on_hand` for every variant of the demo data; AC6 for each filter; page 2 starts with the balance brought forward; staff sentinel test, and the return-number probe; the filtered PDF and Excel; query count constant; both exports timed at their cap.
- **C, D:** each source label, deleted variant, changed SKU, first price (no old price), owner-only 403 for staff.
- Commands: `ruff check .`, `ruff format --check .`, `mypy` (curated list), `lint-imports`, `manage.py makemigrations --check`, full `pytest`, e2e (click into each page, `window.__spa` kept), ui-verifier at 360 / 390 / 768 / 1280 and Lighthouse mobile.

## 9. Owner questions (the default is used unless the owner says otherwise)
| # | Question | Default |
|---|---|---|
| Q1 | Do staff see the stock ledger? | Yes, without purchase rates and notes. The price report is for the owner only |
| Q2 | When does a sale leave the stock in the ledger? | When it is delivered or sold at the counter, as the stock works today |
| Q3 | Which date orders a backdated purchase? | The day it was entered; its own date is shown on the row |
| Q4 | Build order | A in release 1. After the release: portal design, then **plan-029 B to D**, then plan-026, then plan-027 |

## Review 1 (architect, adversarial, 2026-12-28, on v1.0)
Verdict: A build-ready once F1-F3 are in; B to D not build-ready (one blocker). All 15 findings accepted and written into v1.1. The main ones were checked against the code before accepting. v1.1 itself has not been reviewed again; B to D get a short re-check before they are built.

| # | Severity | Finding | Where |
|---|---|---|---|
| F1 | major | A `product` default hides a forgotten caller; `create_product` was missing | §4.1, AC1 |
| F2 | major | A is not in the release scope and "18:00" is after the test run | §5, Q4 |
| F3 | minor | Purchase call sites and test files were imprecise | §3, §4.1, §5 |
| F4 | **blocker** | Links cannot work inside the sandboxed report frame | §4.4 |
| F5 | major | "Who and why" was missing | AC11, §4.2 |
| F6 | major | AC4 and AC6 contradicted each other under a filter | AC4, AC6 |
| F7 | major | Wrong cost source for write-offs and purchase returns; mixed IVA averages | §4.2 |
| F8 | major | Purchase return number leaked to staff, also through the filter | AC8, §4.2 |
| F9 | major | One plan-027 key would leak names to custom roles | §5 |
| F10 | major | plan-027 baselines and the order after the release | §5, Q4 |
| F11 | minor | Opening computed before grouping | §4.2 |
| F12 | minor | Old supplier credits had no rule | §4.2 |
| F13 | minor | Customer wording differed from the portal | §4.2 |
| F14 | minor | The release copy has no price log | §3, §4.3 |
| F15 | minor | Limits and mypy coverage were assumed | §4.4, §5 |

Confirmed by the review: one writer of prices; no reader breaks on the new key; every change of `on_hand` has its movement; the grouping loses no units; the sale booking time; the order by `(at, id)`; the import layers and URLs.
