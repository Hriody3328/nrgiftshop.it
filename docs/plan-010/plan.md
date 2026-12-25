# Plan 010 — Offers
Status: **BUILT 2026-12-23 (home PC), reviewed, not committed; see "Build notes" at the end.** v1.1 (adversarial review 2026-12-23: approve with amendments; "Review amendments v1.1" at the end overrides everything above), approved for building 2026-12-23 (owner: "offer doro, r full complete koro"; Q1 optional banner image, Q2 normal price above the max, Q6 running offer editable: owner picked the recommended answers; Q3–Q5, Q7–Q9 take the recommended defaults) · Created: 2026-12-23 · Requirement: [BRD 01 §5, §5.1–5.3](../BRD/01-storefront.md), [BRD 08](../BRD/08-menus.md) (Offerte menu), [BRD 04 §2, §6](../BRD/04-portal.md), [BRD 05 R18](../BRD/05-reports.md), [BRD 00 Q25, D4, D6](../BRD/00-overview.md), [BRD 12](../BRD/12-coupons.md) · Builds on: [plan-005](../plan-005/plan.md) (O2, O4, V26, lock order step 5, T08), [plan-011](../plan-011/plan.md) (registry, K31 seam, coupon pattern) · Decisions: [0006](../decisions/0006-paypal-verification-gate.md), [0008](../decisions/0008-solid-coding-principles.md), [0009](../decisions/0009-mobile-first.md), [0011](../decisions/0011-spa-navigation.md), [0012](../decisions/0012-portal-english-only.md)

> **What this plan owns:** the offer rules (price maths, split lines, offer qty), the offer pricing provider and its reservation (`OfferUse`), the storefront offer surfaces (shop filter + banner, home strip + hero card, menu dot, card / product / cart prices, checkout re-price message) and the owner portal screens **Offers** (+ product table "Offer price" column and the product-edit note).
> **Payment bypass rule (D0006):** an offer only lowers `unit_price` of a quote line (never below € 0.01) inside `quote()`. It never writes a Payment or a credit and never confirms an order. `total > 0` stays enforced in the DB; PayPal amounts stay `order.total`.
> **Out of scope:** the plan-009 `Banner` model and content editor (offers keep their own images; a later plan may add an optional Banner FK), automatic offers by rule, per-customer offer limits, offer qty restored on a return (D4), Excel export of R18 (plan-014).

## Goal and acceptance criteria

### Functional
| # | Criterion |
|---|---|
| F1 | The owner creates an offer in the portal: title IT/EN, optional subtitle IT/EN, slug (auto), start and end date-time (Europe/Rome), priority, max qty per order, "hide when sold out", optional shop banner images (desktop + mobile), and lines (product → variants, discount %, € off or fixed price, offer qty per variant). A live preview renders the storefront partials. |
| F2 | Status is derived: Scheduled / Active / Ended. The offer starts, stops at its end time and at its qty with no staff action. |
| F3 | Offer qty can never exceed the variant's available stock at save, and a buyer can never get more offer-priced units than `min(left, stock, max per order)`. Two buyers racing for the last unit: one gets the offer price, the other is re-priced. |
| F4 | Mixed cart: one line per variant in the cart; above the offer qty left (or the max per order) the quote splits into an offer part and a normal part (2 × € 24 + 1 × € 32) with a short note. Order, PayPal amount and receipt use the same numbers. |
| F5 | Cards, product page, cart and checkout show the offer price, the struck list price and the "−N %" badge. "You save" counts the offer savings. Free shipping uses the subtotal after offers; coupons skip offer parts (K4). |
| F6 | Offer ends (or sells out, or is edited) while the item is in the cart: the server re-prices and checkout shows "The offer has ended, price updated" (IT/EN); the customer confirms the new total. |
| F7 | Shop: "Offerte / Offers" filter (only while an offer is active; one entry per offer when several), offer banner above the grid, home thin strip + real hero offer card with countdown, header / mobile menu "Offerte" with a red dot only while active. |
| F8 | Frozen order: each offer-priced line keeps list price, paid price and an `OfferUse` row (offer line, qty). Later offer or price edits never touch placed orders. |
| F9 | Reserve at placement, release on expire / cancel / reject / delivery refused (D4), consume on deliver; a return never gives qty back. Counter sale applies active offers automatically (D6). |
| F10 | Portal list (status cards All / Active / Scheduled / Ended with counts, live search), detail = R18 (per variant: offer qty / reserved / sold / left, owner margin), New, Edit, Duplicate, End now, Delete (scheduled, unused). Owner only; every write audit-logged. Products table "Offer price" column; product edit "On offer: Natale −20 % until 24/12" (staff see it too). |

### Rules (each has a test)
| # | Rule |
|---|---|
| OF1 | **Status.** `Scheduled` = `now < starts_at`; `Active` = `starts_at ≤ now < ends_at`; `Ended` = `now ≥ ends_at`. Never stored. `ends_at` required, CHECK `ends_at > starts_at`. |
| OF2 | **Price maths** (Decimal, 2 places, ROUND_HALF_UP; base = `variant.price`). `pct`: `round(price × (100 − v) / 100)`; `amount`: `price − v`; `fixed`: `v`. Pure function `offer_rules.offer_price(price, type, value)`. |
| OF3 | **Line validity at save.** `pct` 0.01–99.99, `amount` > 0, `fixed` ≥ 0.01; the resulting price must be ≥ 0.01 and < `variant.price`, else the line is refused (422, names the variant). Variant must be active and priced. At quote time a line whose computed price is ≥ the current price or < 0.01 (the owner changed the price later) is treated as **not on offer** (no split, normal price). |
| OF4 | **Offer qty.** `offer_qty ≥ 1`, and `offer_qty ≤ available_for(variant)` at save (stock shown beside the field, refused above). On edit `offer_qty ≥ reserved_qty + sold_qty`. Later stock drops are covered by OF7. DB CHECK `0 ≤ reserved_qty + sold_qty ≤ offer_qty`. |
| OF5 | **Overlap.** A variant is in only one offer whose `[starts_at, ends_at)` overlaps. DB: `ExclusionConstraint(variant WITH =, tstzrange(starts_at, ends_at) WITH &&)` on `OfferLine` (btree_gist). Service checks first, under the lock, and answers 422 with the clashing offer's title; the constraint is the net (IntegrityError → same 422). |
| OF6 | **Window copy.** `OfferLine.starts_at / ends_at` are copies of the offer's, written by the same service call that edits the offer (create, edit dates, End now). The stock check (OF21) compares them. |
| OF7 | **Effective offer qty** per cart line: `n = min(offer_qty − reserved − sold, line.qty, max_qty_per_order or line.qty)`. `line.qty ≤ available` is already enforced by `BaseProvider` (SHORT_STOCK), so stock is covered. `n ≤ 0` → normal line. |
| OF8 | **Split.** The offer provider replaces one error-free base `QuoteLine` by an offer part (`qty = n`, `unit_price = offer price`, `list_price` unchanged, `on_offer=True`, `offer_line_id`) followed by a normal part (`qty − n`, base price) when `n < qty`. Parts keep the base line's position in `state.lines` (offer part first). The cart keeps one `CartItem` per variant (unique `(cart, variant)`); the `DUPLICATE` rule stays on `items`, so a split never trips it. |
| OF9 | **Max per order** (`Offer.max_qty_per_order`, NULL = none) applies **per variant line**: units above it are charged at the normal price on the normal part, with the note `offer_max`. (Q2 alternative: block the extra units.) |
| OF10 | **Totals.** After splitting the provider recomputes `state.subtotal = Σ line_total` and `state.savings = Σ (list_price − unit_price) × qty` over error-free lines (`apply_discount` is not used: offers change prices, not `coupon_discount`). Units, `ORDER_UNITS_CAP` and `total > 0` are unchanged. |
| OF11 | **Coupon interplay.** Only offer parts have `on_offer=True`; the coupon rules (K4, `offer_only`) are unchanged. The `ord_coupon_needs_code` CHECK holds because offers never write `coupon_discount`. Order of maths: offer → coupon → shipping → deposit. |
| OF12 | **Facts.** The offer loader runs on **every** quote, receives the quote's variant ids and reads active offer lines in **one query** (none when the id list is empty). Facts are frozen `OfferFact(variant_id, offer_line_id, offer_id, discount_type, value, left, max_per_order, stamp)`; the provider reads only `ctx.facts["offer"]` and `ctx.now`. `quote()` stays pure. |
| OF13 | **Fingerprint.** `Quote.offers` = sorted `[offer_line_id, qty, unit_price, stamp]` of offer parts; `canonical()` carries it (and each line tuple gets `offer_line_id or 0`). `stamp = OfferLine.updated_at` (set explicitly by every edit; counters never touch it, so a purchase does not invalidate other shoppers). The split line set is well defined when sorted. |
| OF14 | **OfferChanged (409).** `OfferChanged(PriceChanged)` carries `reason` `ended` / `changed`. In `place_order` on a fingerprint mismatch: coupon refusal first (K15), then `offer_differs(token, quote)` → `OfferChanged` (`ended` when an offer line in the token is absent now), else `PriceChanged`. Checkout catches `OfferChanged` before `PriceChanged` (as for `CouponRefused`), re-renders with the new totals and the message "The offer has ended, price updated" / "The offer has changed, prices updated". |
| OF15 | **Reserve under lock** (lock step 5, offer rows before coupon rows). `OfferProvider.reserve(order, q)` sums qty per `offer_line_id`, locks the `OfferLine` rows `select_for_update().order_by("pk")`, re-checks `starts_at ≤ now < ends_at` at the DB clock, `left ≥ qty`, `qty ≤ max_per_order`, `updated_at == stamp`; any failure raises `OfferChanged` (whole placement rolls back, nothing created). Then `reserved_qty += qty` and one `OfferUse(reserved)` per offer part. |
| OF16 | **Quote line → order line mapping.** `create_lines` writes `position = index in q.lines` and returns rows in that order. `reserve` loads `order.lines.order_by("position")` and zips with `q.lines`; it asserts `variant_id`, `qty`, `unit_price` equal (mismatch = bug → raise, rollback). The offer part's order line gets the `OfferUse`. No `OrderLine.offer_line` column (V26). |
| OF17 | **Release.** On expire / reject / delivery refused / finish cancel (through `release_stock`): lock the order's `OfferLine` rows by id, flip `reserved → released` with a conditional UPDATE, `reserved_qty −= qty` for the rows that flipped. Idempotent; a second call changes nothing. |
| OF18 | **Consume.** On deliver: `reserved → consumed`, `reserved_qty −= qty`, `sold_qty += qty`, even if the offer ended or was edited meanwhile. A missing reserved row logs `marketing.offer_use_missing` and never blocks delivery. Idempotent. |
| OF19 | **Returns** never release a consumed use (BRD 00 D4). |
| OF20 | **Counter sale** (D6): the offer slot is in `COUNTER_SLOTS` already; reserve and consume run back to back in the same transaction, between `sell_unreserved` and `record_costs`. The portal counter preview uses the same quote, so it shows offer prices. |
| OF21 | **Stock check.** `register_check`: for every `OfferLine`, `reserved_qty == Σ OfferUse(reserved)` and `sold_qty == Σ OfferUse(consumed)`; and the line window equals its offer's window (OF6). |
| OF22 | **Editing a running offer.** Allowed: title, subtitle, banner, priority, max qty, hide flag, discount type / value of a line, `offer_qty` (≥ reserved + sold), `ends_at`. `starts_at` is locked once the offer has started. A line with any `OfferUse` cannot be removed (set its qty to the used count instead). Added lines must pass OF3–OF5. Placed orders stay frozen; carts re-price (OF13). |
| OF23 | **End now / Delete / Duplicate.** End now sets `ends_at = now` on the offer and its lines (refused if not started: delete or edit instead; refused if already ended). A Scheduled offer with no `OfferUse` may be deleted; an Ended or used one is read-only except Duplicate (`new?from=<id>`, dates empty, lines copied). `OfferUse.offer_line` is PROTECT. |
| OF24 | **Hide when sold out.** With `hide_when_sold_out`, a product is left out of shop listings, facets, search and the home grid while the offer runs and **every** buyable variant of the product sits on this offer with `left = 0`. The product page by direct link still works (normal price). Without the flag a sold-out line simply goes back to the normal price (no badge). |
| OF25 | **Storefront prices.** One marketing selector `offer_prices(variant_ids, now)` (the loader's query) gives `OfferPrice(variant_id, offer_id, title, price, list_price, pct, left, ends_at)`; listing pages call it **once per page**, never per card. A line with `left = 0` or no stock shows no offer. `pct = round((list_price − price) / list_price × 100)` from the list price (compare-at or price). |
| OF26 | **Menu and filter.** `offers_active` is true only while an offer is `Active` and has at least one line with `left > 0`; one cheap query per request, only when a template asks (lazy `sf` property). The red dot shows only then. Links go to `?offer=all` (several offers) or `?offer=<slug>` (one). `ShopFilterForm.offer` accepts `all` or a slug of an active offer; anything else is dropped. The filter keeps working with the other filters and with `q` (hidden input). |
| OF27 | **Home.** The thin strip shows the highest-priority active offer (ties: earliest end) as text only: title + "up to −N %" + "Scopri / Shop now" → its shop view. `hero_offer()` returns the real offer (title, `ends_at`, first 3 lines whose product is not sold out); the demo branch stays only for DEBUG. The countdown JS is unchanged. |
| OF28 | **Portal permissions.** Menu `offers` / `new-offer` stay `OWNER_ONLY`. Pages `@require_role(Role.OWNER)`; create and edit also use the coupon re-auth pattern (D2 of plan-011: `reauthentication_required()`, `formage` token, a refused POST re-renders 422 with the posted values). End now, Delete need no re-auth. Services re-check the owner (`require_owner`). Stale guard `loaded_at` vs the offer's `updated_at` under the row lock (409). |
| OF29 | **Audit.** `log_activity`: `marketing.offer.created / updated / ended / deleted`; data = offer id, slug, changed field names, line count. No customer data. Labels in `apps/portal/activity/labels.py`. |
| OF30 | **Banner images.** Optional `banner_desktop`, `banner_mobile` through `validate_image_upload` + `normalize_image` (WebP), stored under `offers/`; the old file is deleted when replaced. Without an image the shop banner is a styled card (title, subtitle, "up to −N %", end date). All text escaped; the image alt = title. |
| OF31 | **Preview.** An owner POST that writes nothing renders the storefront partials (`marketing/_offer_banner.html`, `_offer_strip.html`, one product card with offer price) for the posted values, IT and EN. |
| OF32 | **R18 detail.** Per offer line: offer qty, reserved, sold, left, and **owner margin** = Σ `OrderLine.profit` of consumed uses (owner only; staff never see cost, plan-008 rule). Counts come from the counters, margin from one aggregate query. |
| OF33 | **Delete blocker.** `catalogue_hooks.py` also blocks deleting a variant that has an `OfferLine` of an offer that is not Ended (as for coupon targets, D21 of plan-011). |

## Approach (and rejected alternatives)
- **Offers live in `apps.marketing`** next to coupons. Layering stays `portal | storefront > marketing > orders > stock > catalogue`; `orders` never imports `marketing`. Models sit in `apps/marketing/offer_models.py`, re-exported by `models.py`, so the coupon file does not grow further.
- **Orders seams stay generic.** `QuoteLine.offer_line_id: int | None` (opaque id), `Quote.offers`, `OfferChanged`, a facts loader that can run without a coupon code. The offer maths, facts and `OfferUse` are marketing code registered in `MarketingConfig.ready()` (`register_provider("offer", ...)`, `register_facts_loader("offer", ..., always=True)`). The marketing system check also fails when the `offer` slot holds the no-op.
- **Split inside the provider.** The cart keeps one `CartItem` per variant (unique constraint, simple UI). `cart_view` maps by variant, so `CartLine` gains `parts` (one or two `CartPart(qty, unit_price, line_total, on_offer)`); its `unit_price` is the first part's.
- **Counters + use rows.** `OfferLine.reserved_qty / sold_qty` are real columns (data-model §9, cheap `left`, CHECK); `OfferUse` rows are the truth that the stock check compares. Counters change only under the `OfferLine` row lock, in id order (lock step 5), so no new deadlock path: release / consume take the same locks as reserve.
- **Overlap by exclusion constraint** (needs `btree_gist`, `BtreeGistExtension()` in the migration). Rejected: service-only check (a race could double-book a variant); trigger (more code than the constraint).
- **Rejected:** a separate "offer stock" or a second `VariantStock` (BRD 5.1: an offer qty is a slice of the same stock); `OrderLine.offer_line` FK (dropped by V26 on purpose); a second `CartItem` per split (breaks `unique(cart, variant)` and every cart count); storing the offer price on `Variant` (the offer must end on its own with no write); page / fragment caching of offer prices (none exists today, keep it so); the plan-009 Banner model (not built; Q1).

## Work packages (non-overlapping files)
Build order: **OF-A and OF-B in parallel as far as the interface allows (agree the names in the OF-B section first), merge, then (OF-C ∥ OF-D), then OF-E.** OF-B is small and gets its own money-safety review.

| WP | Owner files | Content |
|---|---|---|
| **OF-A Marketing core** | new `apps/marketing/{offer_models,offer_rules,offer_facts,offer_provider,offer_selectors,offer_checks,offer_messages}.py`, `apps/marketing/services/{offers,offer_uses}.py`, `apps/marketing/migrations/0002_offers.py`, `apps/marketing/tests/test_offer_{rules,provider,services,uses,races,selectors,checks}.py`; edit `apps/marketing/{models,apps,checks,facts,catalogue_hooks}.py` | Models + constraints + `BtreeGistExtension`; `offer_price`, `split_line`, `pct_of`; `load_offer_facts(*, variant_ids, now, **_)` (1 query); `OfferProvider` (`quote` OF7–OF11; `reserve/release/consume` via `services.offer_uses`); services `create_offer`, `update_offer`, `end_now`, `delete_offer`, `duplicate_input`; selectors `offer_list`, `offer_status_counts` (one aggregate), `offer_detail` (R18), `offer_prices`, `active_offers`, `hidden_product_ids`, `offer_for_product`, `offer_banner_card`; registration, system check, stock check, delete blocker. Existing coupon loader gains `variant_ids` / `**kwargs`. |
| **OF-B Orders seam** | `apps/orders/pricing.py`, `pricing_providers.py`, `fingerprint.py`, `errors.py`, `selectors.py`, `cart/selectors.py`, `services/{placement,_lines,counter}.py`, `apps/storefront/views/checkout.py` (only the `OfferChanged` branch + message), tests `apps/orders/tests/{test_pricing,test_fingerprint,test_place_order,test_cart,test_selectors,test_counter_access,pricing_helpers}.py` | `QuoteLine.offer_line_id`; `QuoteState/Quote.offers` (stamp strings built by the provider); `canonical()` + `offer_differs(token, quote)`; `OfferChanged(PriceChanged)`; `load_facts(*, coupon_code, customer, now, variant_ids=())` passes `variant_ids` to every loader and skips only loaders registered without `always=True` when the code is blank; `build_context` passes `[i.variant_id for i in items]`; `create_lines` returns rows in quote order (already) and the position contract of OF16; `place_order` raise order (OF14); `cart_view` aggregates quote lines per variant into `CartLine.parts` + the `offer_max` / split notices; `free_ship_left` unchanged. `release_stock`, `lifecycle`, `COUNTER_SLOTS` need **no** change (they already iterate `get_providers()`). |
| **OF-C Storefront** | `apps/storefront/forms.py`, `views/shop.py`, `selectors/{shop,cards,product,home,offer}.py`, `context_processors.py`, `urls.py` (none expected); templates `storefront/shop/{page,_filters,_results}.html`, `storefront/home/{index,_hero_offer}.html`, `storefront/partials/{header,mobile_menu}.html`, `storefront/product/_info.html`, `storefront/cart/{_lines,_summary}.html`, `storefront/checkout/{_summary,checkout}.html`, `catalogue/partials/product_card.html`, new `marketing/{_offer_banner,_offer_strip}.html`, `storefront/partials/offer_strip.html`; `static/storefront/js/product.js`, `static/storefront/css/{shop,home,cart,product}.css`; tests `apps/storefront/tests/{test_offers_shop,test_offers_cards,test_offers_cart,test_shell,test_checkout_views}.py` | Filter + facet + banner; strip + hero; menu dot (fix `?offer=1`); card / product / cart / checkout display; `hide_when_sold_out` exclusion; `ShopCard` gains `offer` (price, list, pct, ends_at) filled by one `offer_prices` call per page. The shared `product_card.html` snapshot test is updated deliberately. |
| **OF-D Portal** | new `apps/portal/marketing/{views_offers,forms_offers,views_offer_preview}.py`, edits `apps/portal/marketing/{urls,texts}.py`, `apps/portal/{urls,menu}.py`, `apps/portal/catalogue/{tables,views}.py` (column + note), `apps/portal/activity/labels.py`; templates `portal/offers/{list,_rows,detail,form,_line_block,_pick,_preview,end,delete}.html`, `portal/products/edit.html` (note); `static/portal/offers.css`; tests `apps/portal/tests/{test_offer_pages,test_placeholder_routes,test_home}.py` | Pages below; routes spliced above the portal catch-all (`apps/portal/urls.py:27`); menu `offers` → `path="/portal/offers/"`, `new-offer` → `path="/portal/offers/new/"`. |
| **OF-E Tests, seeds, i18n, docs** | `tests/e2e/offer_seed.py`, `tests/e2e/test_offer_portal_ui.py`, `tests/e2e/test_offer_storefront_ui.py`, `tests/e2e/test_spa_nav.py`, `tests/e2e/test_mobile_layout.py`, `locale/{it,en}/LC_MESSAGES/django.po` (+ `.mo`), `docs/ROADMAP.md`, `.x/` notes | Seeds (an active "Winter" offer with qty 5, a scheduled one, an ended one); e2e; IT msgids (storefront only; the portal is English); mobile matrix. |

Dependencies: C and D need A (selectors, services) and B (`CartLine.parts`, `OfferChanged`). E needs all.

## Data / migrations
```text
marketing.Offer
  slug char(60) UNIQUE · title_it, title_en char(120) · subtitle_it, subtitle_en char(160) blank
  starts_at, ends_at timestamptz (CHECK ends_at > starts_at) · priority smallint default 0
  max_qty_per_order int NULL (≥ 1) · hide_when_sold_out bool default false
  banner_desktop, banner_mobile ImageField NULL/blank (upload_to offers/)
  created_by FK User PROTECT NULL · created_at · updated_at (stamp, set explicitly; no auto_now)
  index (starts_at, ends_at)
marketing.OfferLine
  offer FK CASCADE · variant FK catalogue.Variant PROTECT · discount_type pct|amount|fixed · value dec(10,2) > 0
  offer_qty int ≥ 1 · reserved_qty int ≥ 0 · sold_qty int ≥ 0 · CHECK reserved_qty + sold_qty ≤ offer_qty
  starts_at, ends_at timestamptz (copied, OF6) · updated_at (stamp, OF13)
  UNIQUE (offer, variant) · EXCLUDE USING gist (variant WITH =, tstzrange(starts_at, ends_at) WITH &&)
  index (variant, ends_at)
marketing.OfferUse
  offer_line FK PROTECT · order_line OneToOne orders.OrderLine PROTECT (owned here, V26) · qty int > 0
  state reserved|released|consumed · reserved_at · released_at NULL · consumed_at NULL (CHECK timestamp matches state)
  index (offer_line, state)
```
- `0002_offers` depends on `0001_initial`, the latest `catalogue` and `orders` migrations; first operation `BtreeGistExtension()`. Reverse drops the tables, the extension is left in place. **No orders migration** (nothing changes on `Order` / `OrderLine`).
- All additive, no backfill. Run it on a copy of the dev DB; check that `makemigrations --check` is clean (the exclusion constraint must be in `Meta.constraints`).
- Fingerprint tokens change shape once at deploy: open checkout pages get one 409 (accepted, as in plan-011).
- No admin registration: the portal is the only UI.

## API contract (endpoints, request/response)
No new JSON API. Storefront responses are unchanged except the extra fields below; checkout keeps `Cache-Control: no-store`.

| Method & path | Who | Request | Response |
|---|---|---|---|
| `GET /<lang>/shop/?offer=all\|<slug>` | anyone | + existing `cat, occ, per, q, page` | `shop/page.html` / `#shop-results` fragment; banner above the grid; unknown value dropped. |
| `GET /<lang>/` (home) | anyone | — | strip and hero card only while an offer is Active. |
| `POST /checkout/` | as today | prices still ignored (O1) | + **409** `OfferChanged` (notice "The offer has ended, price updated"; totals re-rendered). |
| `GET /portal/offers/` | owner | `q`, `status=active\|scheduled\|ended`, `page` | list / `_rows.html` for paging. |
| `GET, POST /portal/offers/new/` (+ `?from=<id>`) | owner, POST re-auth | form + `loaded_at`, `issued` | **303** → detail · **422** · re-auth redirect. |
| `GET /portal/offers/<id>/` | owner | — | detail (R18). |
| `GET, POST /portal/offers/<id>/edit/` | owner, re-auth | form | **303** · **422** · **409** stale · **404** · Ended: read-only page. |
| `GET, POST /portal/offers/<id>/end/` | owner | — | confirm page · **303** + message · **409** (not started / already ended). |
| `POST /portal/offers/<id>/delete/` | owner | — | **303** · **409** (started or has uses). |
| `POST /portal/offers/preview/` | owner | form fields | `_preview.html` **200**, no writes. |
| `GET /portal/offers/products/` | owner | `q` (≥ 2 chars), `exclude` ids | `_pick.html` (≤ 20 products, `find_variants` pattern). |
| `GET /portal/offers/lines/product/<id>/` · `/lines/category/<id>/` | owner | `index` | `_line_block.html` (one block per product, with stock per variant). |

Form fields (no JS state, parsed from the POST by a form class): `title_it, title_en, subtitle_it, subtitle_en, slug, starts_at, ends_at` (datetime-local, Europe/Rome), `priority, max_qty_per_order, hide_when_sold_out, banner_desktop, banner_mobile, remove_banner_*`, and per product `p<id>_type`, `p<id>_value`, per variant `v<id>_on`, `v<id>_qty`.

**Service signatures** (OF-A):
```python
create_offer(*, actor: User, data: OfferInput) -> Offer            # OfferInput: fields + lines: list[LineInput]
update_offer(offer_id: int, *, actor: User, loaded_at: datetime, data: OfferInput) -> Offer
end_now(offer_id: int, *, actor: User) -> Offer
delete_offer(offer_id: int, *, actor: User) -> None
offer_uses.reserve(order: Order, quote: Quote) -> None             # OF15, OF16
offer_uses.release(order) -> int ; offer_uses.consume(order) -> int  # OF17, OF18
offer_rules.offer_price(price, discount_type, value) -> Decimal
offer_rules.split_line(line: QuoteLine, fact: OfferFact, now) -> list[QuoteLine]
offer_selectors.offer_prices(variant_ids, now) -> dict[int, OfferPrice]
```
Lock order inside `create_offer / update_offer / end_now`: the Offer row, then its `OfferLine` rows by id, then (for the overlap check) other `OfferLine` rows of the same variants by id. They never take stock or order locks.

## UI (pages, states)
Phone first (360 px). Inputs ≥ 16 px, taps ≥ 44 px, no inline script / style (D0011), page JS only on `htmx:load`. Portal English; storefront IT/EN.

**Storefront**
- **Menu.** "Offerte" link in the header and mobile menu with a small red dot (CSS, 8 px, `aria-label` "active offers") only while active.
- **Shop filters (360).** Offers chip first in the chips row, then categories; the sidebar group on 1024+. With several offers: a list "Tutte le offerte" + one entry per offer. A hidden `offer` input keeps it through the live search; `hx-disinherit` where needed.
- **Shop banner.** Above the grid: mobile image full width (4:3 crop) or the styled card (title, subtitle, "fino a −30 %", "Termina il 24/12 alle 23:59"); stacks below 768, image + text side by side above. Desktop image from 768.
- **Home strip.** One line under the header: "Winter Offer · fino a −30 % · Scopri →"; text truncates with an ellipsis, the whole strip is one 44 px tap target; hidden when no offer. Hero card unchanged in layout.
- **Cards / product page.** Offer price in the accent colour, struck list price, "−20 %" badge (offer badge wins over "new"); product page: variant change swaps price, struck price and badge, and shows "Only N at this price" when `left ≤ 5`. A sold-out variant shows the normal price.
- **Cart drawer / page / checkout.** A split variant shows two rows under one product: "2 × € 24.00 Offer" and "1 × € 32.00" with the struck list price on the first, and the note "Offer price applies to 2 units (all that are left)" / "…to the first 2 units per order". Summary: Subtotal · You save · Shipping · Total. After `OfferChanged` the checkout re-renders with a top notice (`role="alert"`) and the Confirm button still works. Empty / sold-out / ended offer: simply normal rows.

**Portal list `/portal/offers/` (360).**
- Status cards (All / Active / Scheduled / Ended) in a horizontal scroll row; counts from ONE aggregate query that mirrors the filter. Live search (`hx-get`, same `s-toolbar` as coupons); owner pager rule (D22): numbered pager + rows per page from 768, scroll-load on phones.
- Card per offer: title + status badge, "Natale · 12 lines", dates in one line, "Sold 7 / 40", "Ends in 3 d" for Active. Table from 768 with the same columns. Sticky "+ New offer"; "⋯" menu (Duplicate, End now, Delete) 44 px.
- States: empty ("No offers yet" + New) · no results · paged.

**Portal form (360).** One column: Basics (titles, subtitles, slug) → When (start, end) → Rules (priority, max per order, hide when sold out) → Banner (two uploads with thumbnails, "Remove") → Products. Products: search box (≥ 2 chars, results as 44 px rows, "Add"), "Add a whole category" select; each product is a `<details open>` block: name, discount type radios (cards) + value, then one row per variant (checkbox, label, normal price → offer price shown by the server on preview, offer qty input, "available N" beside it). Preview is a `<details open>` card at the top on phone (sticky right column from 1024): strip, shop banner, one card with the offer price; IT / EN tabs; refresh `input changed delay:400ms from:closest form`. Sticky Save bar. States: validation 422 (error under the field, posted values kept) · stale 409 (banner + reload) · overlap 422 ("Candela is already in Natale until 24/12") · locked fields when started · Ended read-only · re-auth.

**Portal detail (R18).** Header (title, status, dates, actions). Per product a table (phone: stacked cards): Variant · Normal → Offer price · Offer qty · Reserved · Sold · Left · (owner) Margin; totals row. Link "View in shop" while Active.

**Products table / product edit.** Column "Offer price" (before "status"): "€ 24.00 · Natale" or "—", from one page-level `offer_prices` call. Product edit: info line "On offer: Natale −20 % until 24/12" (link to the detail for the owner).

## Risks
| Risk | Mitigation |
|---|---|
| Two buyers race for the last offer unit | OF15: lock `OfferLine` by id, re-check `left`; T08 race test on PostgreSQL (`transaction=True`, `run_threads`). |
| Deadlock | Offer lock only at step 5 in id order; release / consume lock the same rows in the same order; offer services never take stock or order locks. Test: placement racing `end_now` and `update_offer`. |
| Wrong order line gets the use (split) | OF16 position contract + assert on variant, qty, price; test with split + two variants. |
| Money safety of the seam change | OF-B is small, pure, reviewed alone; Hypothesis test: for random carts and offers `0 < total`, `subtotal = Σ lines`, `savings ≥ 0`, offer price < list price, Σ offer qty ≤ left. |
| Existing query-count tests | The offer loader adds **1 query per quote with items**; the `0 queries for a blank coupon` rule (R6 of plan-011) now means "no coupon queries". Update `test_selectors` / `test_cart` counts deliberately; empty cart = 0 queries. |
| Listing N+1 | One `offer_prices` call per page; `django_assert_num_queries` on shop, home, product page, cart. |
| Offer ends in the cart | Fingerprint carries the offers; re-price + specific message (OF14); PayPal amount is always server-side `order.total`. |
| Overlap double-booking | DB exclusion constraint + service check; test with two threads. |
| Variant price changed under a running offer | OF3 quote-time guard (no offer if price ≥ base). |
| Counter drift | Stock check OF21; counters change only through the two services. |
| Banner upload abuse | `validate_image_upload` (type, size, pixels), re-encode to WebP, owner only, alt text escaped. |
| Clock edges | Single rule `starts_at ≤ now < ends_at`; reserve uses the DB/`timezone.now()` clock, not the quote's `now`; boundary tests at both ends. |
| `hide_when_sold_out` hides too much | OF24 requires every buyable variant sold out; direct link still works. |
| Payment bypass | Offers only change `unit_price` ≥ 0.01; no ledger writes; gate unchanged (D0006). |

## Verification (exact commands, UI checks)
```bash
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check apps tests
.venv/Scripts/python -m mypy
.venv/Scripts/lint-imports
.venv/Scripts/python manage.py makemigrations --check --dry-run
.venv/Scripts/python manage.py check
TEST_DB_NAME=test_nrgift_main .venv/Scripts/python -m pytest apps tests --ignore=tests/e2e -q -p no:randomly
# e2e: one file at a time against the e2e server on :8001 (see .x/.memory), with -m mobile
```

| Test | Proves |
|---|---|
| OT01 `offer_rules` table + Hypothesis: all three types, rounding, bounds, price < base, never < 0.01 | OF2, OF3 |
| OT02 provider `quote`: no offer, full offer, split by left, split by max per order, sold out, price changed under the offer, error lines untouched, duplicate item | OF7–OF10, OF3 |
| OT03 Hypothesis over random carts + offers: `total > 0`, `subtotal = Σ line_total`, `savings = Σ (list − unit) × qty`, Σ offer-part qty ≤ left | OF10, OF32-safe |
| OT04 coupon + offer: offer parts skipped, `coupon_share` 0 on them, `offer_only` error, order of maths | OF11 |
| OT05 facts: 1 query with ids, 0 without, window boundaries, ended/scheduled excluded | OF1, OF12 |
| OT06 fingerprint: offer part changes it; counter change without `left` effect does not; `offer_differs`; sorted split set stable | OF13 |
| OT07 `place_order`: offer part + normal part saved, `OfferUse` on the right line, frozen prices; offer edited / ended / sold out between quote and submit → `OfferChanged` 409, nothing created | OF14–OF16 |
| OT08 **Race** (`transaction=True`, 2 threads, `left = 1`): one order with the offer price, the other 409 or normal-price re-quote; counters exact; race vs `end_now` | F3, OF15 |
| OT09 expire / reject / refuse / finish cancel → released, double release no-op, qty back; deliver → consumed after End now; consume twice no-op; missing row logs and delivers; return does not give back | OF17–OF19 |
| OT10 counter sale applies offers; reserve + consume in one transaction; preview equals sale | OF20 |
| OT11 services: create / update / end / delete rules, overlap 422 and the constraint (IntegrityError path), qty ≥ reserved + sold, line with uses cannot go, start locked, stale 409, audit rows without PII, non-owner refused | OF3–OF6, OF22, OF23, OF28, OF29 |
| OT12 stock check detects a manual counter drift and a window mismatch | OF21 |
| OT13 storefront: filter (`all`, slug, invalid dropped, with `q` / `cat`), facet only while active, banner, hide when sold out (listing hidden, direct link works), menu dot, strip, hero, cards / product JSON, cart parts, checkout `OfferChanged` message, IT and EN | OF24–OF27, F5–F7 |
| OT14 portal pages: list counts (`django_assert_num_queries`), search, form create / edit / duplicate / end / delete, 422 / 409 / re-auth, staff 403, preview writes nothing, products column and note, R18 numbers + margin owner-only | F10, OF28–OF32 |
| OT15 delete blocker for variants in a non-ended offer; menu routes live (placeholder tests updated) | OF33 |
| OT16 migration forward / back on a DB with orders; exclusion constraint present | Data |
| OT17 query counts: shop page, home, product page, cart view (`django_assert_num_queries`) | OF25 |

**ui-verifier (360 / 390 / 768 / 1280; no horizontal scroll, taps ≥ 44 px, inputs ≥ 16 px, no console / CSP errors; screenshots to `.x/.tmp/`; e2e asserts no reload with `window.__spa` on the portal pages):**
1. Portal: New offer → add product + a whole category → preview updates ~0.4 s → Save (re-auth) → detail shows lines → End now → status Ended; Duplicate opens with empty dates; products table shows the "Offer price" column.
2. Storefront with the seeded Winter offer (qty 5): menu dot, `?offer=all` filter + banner, card badge / struck price, product page variant swap, add 7 → cart shows 5 × offer + 2 × normal, summary "You save", checkout totals equal the cart.
3. End the offer in the portal while the item is in the cart → refresh checkout → "The offer has ended, price updated" and the new total; place the order.
4. Sell out the offer qty → price returns to normal; with "hide when sold out" the product leaves the listing.
5. Home: strip + hero countdown; none when no offer.
6. Lighthouse mobile on `/it/negozio/?offer=all` and `/portal/offers/`: Performance ≥ 85, Accessibility ≥ 90.

**Review gate:** this plan touches orders, stock locks and pricing, so (CLAUDE.md §6) an **independent adversarial architect review** is required before it is called final. `security-auditor` + `reviewer` run after the build.

## Open questions for the owner
| # | Question | Recommended default |
|---|---|---|
| Q1 | Banners: the BRD asks for a home strip image and a shop banner (each with a mobile version). Without plan-009 the offer keeps only the **shop banner** images and the strip is text only. OK for now? | **Yes**: text strip, optional shop banner, styled card without an image. plan-009 can add images later. |
| Q2 | Qty above "max per order": charge the extra units at the normal price (split line), or block them? | **Normal price** with a short note (never loses a sale). |
| Q3 | Max per order: one value per offer applied to each product variant (default) or per line? | **One value per offer**, applied per variant. |
| Q4 | When the offer qty of a line sells out, show the product at the normal price (default) — and optionally hide it (offer flag)? | **Normal price**; flag off by default. |
| Q5 | With several active offers, the home strip shows the highest priority. Rotate instead? | **Highest priority** (ties: earliest end); no rotation. |
| Q6 | Can the owner edit a running offer (discount, qty, end time)? | **Yes** within OF22; placed orders stay frozen. Pause is not offered. |
| Q7 | A Scheduled offer without uses may be deleted; Ended offers stay forever (reports). OK? | **Yes**. |
| Q8 | Ask for the password again on create / edit (like coupons)? | **Yes**; End now and Delete without. |
| Q9 | Counter sale applies offers automatically (D6): should staff see an "Offer" tag per line? | **Yes**, tag only; no override. |

## Assumptions to check before building
1. The VPS PostgreSQL role can `CREATE EXTENSION btree_gist` (a trusted extension on PG ≥ 13); check on dev and on the VPS before the first deploy. If not, the service check stays and the constraint is added by the DB owner once.
2. `reservations.reserve` accepts two `OrderLine`s of the same variant in one order (plan-005 test "two lines of one variant over the limit → 409, not 500" says so); confirm with a split test.
3. `OrderLine.profit` is filled at deliver (`record_costs`) for every line, including split lines, so R18 margin works.
4. `create_lines` returns rows in quote order on PostgreSQL (`bulk_create` sets pks) and `position` is unique per order; verified in code (`_lines.py`), recheck after OF-B edits.
5. `gift_wrap` and `gift_note` carry no price: the note stays on the offer part, the wrap flag on both parts. Confirm in `pricing.py` before building (no wrap fee found there).
6. `apps/portal/catalogue/tables.py register_column` accepts a column with a per-page prefetch (one call for all rows); if not, extend it in OF-D.
7. `apps/storefront/selectors/shop.py` `_filtered` / `_facets` can take an extra exclusion / group without changing the 5 count queries more than +1; if not, fold the offer facet into one grouped query.
8. Media storage and URL for `offers/` images follow the product-image setup (`apps/core/imaging.py`), and Caddy serves them with the same cache rules.
9. No page or fragment cache exists (checked in code for Django; Caddy caches only `/static/`).
10. The `orders_order_frozen()` trigger and `OrderLine` guards do not block inserting two lines of one variant (no unique `(order, variant)`).
11. plan-011 tests that count queries on `build_context` / `cart_view` are the only ones affected by the always-on offer loader.

## Review amendments v1.1 (override everything above)
Independent architect review 2026-12-23: **approve with amendments**. Money core holds (offer price ≥ 0.01 and < price ≤ listed, `ord_line_unit_le_list`, `total > 0`, PayPal = `order.total`).

| # | Sev | Amendment (rule text) |
|---|---|---|
| A1 | Major | **Locks (replaces the line under the service signatures).** `create_offer / update_offer / end_now / delete_offer` lock the Offer row, then ONLY their own `OfferLine` rows in one `select_for_update().filter(offer=…).order_by("pk")`. They never lock another offer's lines. The overlap pre-check is a plain read; the exclusion constraints are the net (IntegrityError → the same 422). Every UPDATE on `OfferLine` comes after that locking SELECT (no bare bulk UPDATE). Race test: placement over offers X + Y vs `update_offer(X)` adding a variant of Y. |
| A2 | Major | **OF4 on edit.** A new line needs `offer_qty ≤ available_for(v)`. An existing line is refused only when `offer_qty` goes up and `offer_qty − reserved_qty − sold_qty > available_for(v)`. Always `offer_qty ≥ reserved_qty + sold_qty`. |
| A3 | Major | **Counter ticket.** `apps/portal/sales/views_counter.py` (`by_variant`, ~126-149) and `templates/portal/counter/_quote.html` join OF-B: group quote parts per variant like `CartLine.parts`, "Offer" tag on the offer part (Q9). Test in `apps/portal/tests/test_counter_sale.py`. |
| A4 | Major | **One product in one active offer** (BRD 01 §5). `OfferLine.product` (FK catalogue.Product PROTECT, copied from the variant at save) and a second exclusion `(product WITH =, tstzrange(starts_at, ends_at) WITH &&, offer WITH <>)`; same 422 with the clashing offer's title. |
| A5 | Minor | **Facts seam.** `register_facts_loader(slot, loader, *, always=False)`. Code loaders keep today's exact call and run only for a non-blank code. `always` loaders are called as `loader(variant_ids=…, now=…)`. `build_context` does `items = tuple(items)` first (the iterable is consumed at `orders/selectors.py:105`). Callers/tests to keep green: `marketing/facts.py`, `orders/tests/pricing_helpers.py`, `test_pricing.py`, `test_selectors.py`, `test_counter_total_and_customer.py`. |
| A6 | Minor | **Migration.** No `BtreeGistExtension()` (its reverse drops the extension; the app role cannot drop a superuser-owned one). Use `RunSQL("CREATE EXTENSION IF NOT EXISTS btree_gist", reverse_sql=RunSQL.noop)`. The extension already exists on dev (checked 2026-12-23) and via `docker/db-init.sql` + CI. Before the VPS deploy check `pg_extension` there. |
| A7 | Minor | **Profit.** There is no `OrderLine.profit`. OF32 margin = Σ `order_line__cost_row__profit` (`OrderLineCost`) over consumed uses; owner only. Assumption 3 corrected. |
| A8 | Minor | **Menu cost.** One `@cached_property active_offers` on `sf` returning (id, slug, title, priority, ends_at, max pct) for Active offers with a line `left > 0`; the dot, the link (`all` or slug), `ShopFilterForm.offer`, the strip, the banner and the hero reuse it. `offers_active = bool(active_offers)`. |
| A9 | Minor | **Query-count tests** to re-baseline deliberately (assumption 11 was wrong): `storefront/tests/test_home.py`, `test_product_views.py`, `test_cards.py`, `test_wishlist.py` (OF-C), `marketing/tests/test_middleware.py`, `portal/tests/test_counter_sale.py`, orders cart/selectors tests (OF-B). |
| A10 | Minor | **Card prices in one place.** Fill `ShopCard.offer` inside `shop_cards` (shop, suggest, home, hero, wishlist) and inside `related_products`, using `offer_rules.offer_price` + the OF3 guard and one `offer_prices` call. A multi-variant card shows the lowest effective price; struck price and % belong to that variant. OF24 also covers `suggest` and `related_products`. Price buckets and sorting stay on the normal price. |
| A11 | Minor | **One clock.** Reserve uses `timezone.now()` read after the line lock (as `marketing/services/uses.py`), not PostgreSQL `now()`. |
| A12 | Minor | **Stamp coverage.** Any edit of a line's discount type / value / offer_qty, or of the offer's max per order, starts_at or ends_at, sets `updated_at` on every line of the offer in the locked transaction. Lines are updated in place (ids stay; never delete + recreate; `OfferUse` is PROTECT). Reserve reads `max_qty_per_order` after the line lock. |
| A13 | Minor | **Window copy.** A line added to a started offer gets `starts_at = now`. OF6 / OF21 check `line.starts_at ≥ offer.starts_at` and `line.ends_at = offer.ends_at`. An edited `ends_at` must be > now (else use End now). |
| A14 | Minor | **OF16 checks.** `zip(..., strict=True)`; assert every `on_offer` part has an `offer_line_id` and every part with an `offer_line_id` is `on_offer` (else raise → rollback). |
| A15 | Minor | **Fingerprint.** `canonical()` also carries `savings`. |
| A16 | Minor | **Preview uploads.** The live preview leaves out the file inputs (`hx-params="not banner_desktop,banner_mobile"`) and shows the saved image or the styled card. Replaced / removed files are deleted with `delete_files_on_commit` (`catalogue/services/_common.py`). |
| A17 | Minor | **Reorder.** `apps/orders/cart/reorder.py` groups order lines by variant (a split order re-adds one cart item with the summed qty). Joins OF-B. |
| A18 | Minor | **Limits.** `/lines/category/<id>/` returns at most 50 products. One form holds about 300 variants (`DATA_UPLOAD_MAX_NUMBER_FIELDS` 1000); the form says so above that. |
| A19 | Minor | **Delete vs start.** `delete_offer` re-checks `starts_at > now` and "no uses" after its locks. Reserve treats a vanished line as `ended`. |
| A20 | Minor | **Release / consume cost** one SELECT per order (no offer flag on the order). Accepted. |

**Owner questions raised by the review — defaults taken (owner may change later):**
- **Coupon on the normal part of a split line:** yes. K4 is per quote line; the normal-price units carry no offer discount, so no unit gets both (BRD 12 "a product never gets both" read per unit).
- **Struck price on an offer part:** the **normal price** the discount is based on (`variant.price`, as in the BRD 01 §5 table), not the compare-at price. The offer part's `list_price = variant.price`; badge % from that price; savings follow. Card / product page show the same. The Omnibus / Codice del Consumo art. 17-bis "lowest price of the last 30 days" rule is for the owner's accountant (note in `.x/.ai-suggest-me/`).
- **Staff and the Offer price column:** shown to every role like the existing Price column (`portal/catalogue/tables.py`); the storefront shows it anyway.
- **Bulk "add to an offer" on the products table and the offer price in the portal product Site-view preview** (BRD 04): deferred to a follow-up (`.x/.ai-suggest-me/`); the Site-view card gets the offer price for free if it renders through `shop_cards`.

## Build notes (2026-12-23, home PC)

Built in the planned order: OF-B orders seam, OF-A marketing core, then OF-C storefront and OF-D portal in parallel, then OF-E e2e / seeds / i18n. Each package had a reviewer pass; the portal and storefront packages also had a security-auditor pass. Every finding was fixed (two fix rounds at most).

**Where things are**
- **Marketing core:** `apps/marketing/offer_{models,rules,facts,provider,selectors,checks,messages}.py`, `services/{offers,offer_uses}.py`, migration `marketing 0002_offers`. The migration creates `btree_gist` IF NOT EXISTS; its reverse is a noop.
- **Orders seam:** `apps/orders/{pricing,pricing_providers,fingerprint,errors,selectors}.py`, `services/{placement,_lines,counter}.py`, `cart/{selectors,reorder}.py`, and the `OfferChanged` message at checkout.
- **Storefront:** `apps/storefront/selectors/{shop,cards,product,home,offer}.py`, `context_processors.py` (`sf.active_offers`), the templates `marketing/_offer_banner.html` and `_offer_strip.html`, `cart/_parts.html`, the shop facet and the header / mobile-menu link.
- **Portal:** `apps/portal/marketing/{views_offers,forms_offers,views_offer_preview,columns}.py`, `templates/portal/offers/*`, `static/portal/offers.css`, and the Offer price column on the products table.

**Changes made during the UI check (after the reviews)**
- **Products table widths:** at 768 px it scrolled sideways (scrollWidth 805). On the dev data at 1280 px the name column fell to 124 px ("Anello Solitari", SKU on two lines), because portal.css gives category / price / variants / status fixed shares from 1200 px. Now (`static/portal/products.css`):
  - the Offer price column shows from 1200 px;
  - the name keeps a 260 px floor, and the fixed shares are smaller (12 / 12 / 8 / 12 %);
  - from 1200 to 1365 px, the variants count and the Demo tag step aside;
  - result: no sideways scroll from 1024 to 1920 px.
- **Re-adding a removed product (offer form):** this made a second block with the same id. Every block now posts a `present` input, and search and the adder skip products already in the form, so a removed product comes back only with Undo.
- **Home hero offer:** items without an image showed a broken image. They now show a placeholder (`.ho-ph`).
- **Shop CLS 0.689 on phones while an offer is active:** the cause was older code. `html.js` was set only by deferred scripts, so the first paint could show the phone filter sheet as a plain block, which then turned into a drawer. The new `static/storefront/js/js-flag.js` is loaded in `<head>` without `defer` (CSP forbids inline scripts) and sets `html.js` before the first paint.

**Verified (2026-12-23)**
- **Static checks:** ruff, ruff format, mypy (197 files), lint-imports (5 kept), and makemigrations (no changes) are all clean.
- **Unit tests:** the storefront tests, 673 passed. For the full suite, see `.x/RESUME.md`.
- **e2e (port 8001):**
  - `test_offer_portal_ui` 5 passed.
  - `test_offer_storefront_ui` 12 passed.
  - `test_storefront_ui` 7 passed and 12 skipped (no seeded multi-variant product).
- **UI widths:** 360 / 390 / 768 / 1280, plus dark mode on the portal. There is no sideways scroll and no console error. The only flags are the known `pc-link` tap-size false positives (the card-wide `::after` is the real tap area).
- **Lighthouse (mobile):**

  | Page | Performance | Accessibility | CLS |
  |---|---|---|---|
  | `/portal/offers/` | 89 | 100 | – |
  | `/it/negozio/` with an active offer | 95 | 98 | 0 |
  | `/it/negozio/?offer=all` | 95 | 98 | 0 |
  | `/it/` | 94 | 95 | 0 |
  | Offer product page | 95 | 95 | 0 |

  On `/it/` and the product page, accessibility is 95 because of an older problem: the gold `.eyebrow` text has a contrast of 2.93 (see `.x/.ai-suggest-me/`).

**Deploy note:** the VPS database needs the `btree_gist` extension. The migration creates it, and `db-init.sql` has it, but if the app role may not create extensions, check before migrating.
