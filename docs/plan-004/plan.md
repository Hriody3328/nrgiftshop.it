# Plan 004: Stock & purchases
Status: **draft v1 (2026-12-12)**. It needs the owner's approval and the **mandatory independent adversarial review** before it is final (stock and cost plan, CLAUDE.md §6). It is built in two runs: **Build A** (stock core, suppliers, purchases, stock screens) and **Build B** (adjustments, damaged stock, rate analysis, alerts).

- Created: 2026-12-12
- Requirement: [BRD 03](../BRD/03-inventory-purchasing.md), [04 §2–4](../BRD/04-portal.md), [05 R6–R8](../BRD/05-reports.md), [09 §4](../BRD/09-returns.md), [00 Q7, Q23, Q31, D3, D5](../BRD/00-overview.md)
- Decisions: D0003, D0006, D0007, D0008, D0009
- Architecture: [data-model §4](../architecture/data-model.md), [process-flows §8, §16](../architecture/process-flows.md)
- Feeds: plan-005 (WP6), 008, 012, 014

> **Owns:** the `stock` app (Supplier, Purchase, PurchaseLine, StockLot, VariantStock, DamagedLot, StockMovement, SupplierCredit), the stock primitives (`lock_stock`, `take_fifo`, `put_back`, `record`), and these portal screens: **Stock, stock card, Purchases (new / detail / edit / void), Suppliers, Adjustments, Damaged stock**. It also owns the stock column of the products table, the rate-change panel, the low-stock digest and the stock check job.
> **Not in this plan:**
> - `StockReservation`, `OrderLineLot`, `StockMovement.order_line`, and `reserve / release / consume_fifo`. They need `orders.OrderLine`, so plan-005 WP6 builds them on top of this plan's primitives.
> - Return receiving (plan-012).
> - The dashboard cards (plan-008).
> - Reports R6–R8, the sold-profit split and Excel export (plan-014).
> - Storefront stock state (plan-003, which uses `available_for`).
>
> **D0006 holds:** nothing here confirms an order or records customer money. `SupplierCredit` is a note of what a supplier owes back. It is not a ledger entry.

## Goal and acceptance criteria
**Done when:** the owner enters purchases at different rates on a phone, and sees lots, stock value and old vs new margin. A staff member enters a purchase in seconds and never sees a cost outside the D3 window.

### Functional
| # | Criterion | Build |
|---|---|---|
| F1 | New app `apps/stock` with the eight tables, DB guards (CHECKs, append-only and invariant triggers) and a backfill that gives every existing variant one `VariantStock` row (all zero). | A |
| F2 | **Suppliers** `/portal/suppliers/`: list, new, edit (owner and staff); deactivate / reactivate (owner). Quick add from the purchase form. | A |
| F3 | **New purchase** `/portal/purchases/new/` (also "+ → New purchase"). Defaults: date = today (Europe/Rome), supplier = the user's last supplier. Steps: search product → pick variant (skipped when there is only one) → qty → unit rate → next line. **Save** creates one lot per line in one transaction. The IVA mode is copied from `ShopSettings.purchase_rates_include_vat` (Q23). Recent products are shown when the search is empty. | A |
| F4 | **Purchases list and detail.** Edit and void follow the rules in Approach 6: the author within 24 h, the owner at any time. Used stock can never be edited away. | A |
| F5 | **Stock list** `/portal/stock/`, one row per variant: available (big), reserved, on hand, damaged. Search (name or SKU), category, chips (All · Low · Sold out · Never stocked). Owner: value at cost per row and the total. | A |
| F6 | **Stock card** `/portal/stock/v/<variant_id>/`: numbers, sibling-variant chips, reorder level (link to the variant edit page), lots, movements. Lot costs and stock value are shown to the owner only. | A |
| F7 | **Products table**: a `stock` column (available summed over the product's variants, Low / Sold out pill) for owner and staff, added with `register_column`. | A |
| F8 | **Adjustments** `/portal/adjustments/` (owner): Count (type the counted qty), Add (new lot with a unit cost, prefilled with the last cost), Remove (gift/sample, lost, other), Return to supplier (from that supplier's lots, with a credit). A note is always required. List of past adjustments. | B |
| F9 | **Damaged stock** `/portal/damaged/`. Staff see quantities only. The owner also sees the cost "at risk" and can: Mark damaged (FIFO from lots), Write off (loss, D5), Repair (back into the origin lot), and To supplier (with a credit). | B |
| F10 | **Rate change panel** on the stock card (owner): old lot vs new lot table, as in BRD 03 §5. It shows the suggested price that keeps the old margin, and one tap sets it. | B |
| F11 | **Rate jump** (new purchase lot ≥ 10 % above the previous comparable lot), owner only. It appears as a badge on the purchase detail line, a note after saving, a pill and a "Rate up" chip on the stock list, and through selector `rate_jumps()` for the plan-008 dashboard. | B |
| F12 | **Low stock**: available ≤ `Variant.low_stock_threshold`, for active variants of active products that have ever had a lot. One Telegram digest per day at 08:00 Rome to **every active portal user, owner and staff** (decided 2026-12-12; email fallback through notify; names and quantities only, no cost). No message when nothing is low. The stock-check drift alert (F13) stays owner-only. | B |
| F13 | **Stock check job**: checks the counters against lots and movements. Any drift sends one alert per day to the owners. | B |
| F14 | Menu items `stock`, `purchases`, `suppliers` and the quick add `new-purchase` get real `path=`s in A; `adjustments` and `damaged` get them in B. The URLs do not change. | A / B |
| F15 | Every write produces exactly one `ActivityLog` row. A no-op edit writes none and shows "Nothing changed." | A / B |

### Security
| # | Invariant (each has a test) |
|---|---|
| S1 | **Roles are checked twice.** Views use `require_role`. Every service takes `actor`, refuses None, customers and inactive users, and **re-reads the actor's role and `is_active` from the DB after taking its locks** (as plan-017 A19 does). Owner-only services refuse staff even when called directly. |
| S2 | **Cost stays confidential.** Staff pages, HTMX fragments, flash messages and error texts never contain: unit cost, line or purchase totals, stock value, margins, last-rate hints, rate jumps or credit amounts. The one exception: the **rates of their own purchases for 24 h after creation** (D3). Selectors are split into `*_public` and `*_with_cost`. Public selectors never select a cost column, and a test checks the SQL. *Note (plan-018, 2026-12-20):* a purchase's payment **status** (Due / Paid, and the row colour) is not money: staff may see it. Payment amounts, types, references, the bill total and the due amount stay under S2/D3. |
| S3 | **Edit window.** Author and `now < created_at + 24 h` (`STOCK_PURCHASE_EDIT_HOURS`), re-checked under the purchase row lock. The owner may edit at any time. Staff never edit another person's purchase (403). |
| S4 | **Owner only:** adjustments, every damaged action, supplier deactivate, supplier credits, rate panel, price update, stock value. |
| S5 | **No IDOR through `entry_key`.** The lookup is scoped to `created_by`. Another user's key returns 409 and reveals nothing. |
| S6 | **Bounds on money and quantities.** Forms use `parse_money` (`MoneyField`). Services re-check: finite, 2 dp, unit cost `0 ≤ x < 100,000.00`, credit `0 ≤ x < 10^8`, qty `1..99,999`. DB CHECKs back these up. Never float. |
| S7 | **No PII in logs.** Supplier changes log ids and field names, never values. Free-text notes stay on the `StockMovement` row (owner screens), not in `ActivityLog.data`. |
| S8 | **CSP unchanged.** No inline script or style, no `hx-on`. JS lives in `static/portal/stock.js`. Templates are autoescaped. |
| S9 | **Stock models are not in Django admin**, so services cannot be bypassed. |

### Stock integrity
| # | Invariant (each has a test) |
|---|---|
| I1 | `VariantStock.on_hand = Σ StockLot.qty_left` and `damaged = Σ DamagedLot.qty_left`. Enforced by services, a **deferred constraint trigger** (the transaction fails at commit), and the F13 job. |
| I2 | **Nothing goes negative.** CHECKs: `0 ≤ qty_left ≤ qty_in`, on_hand / reserved / damaged ≥ 0, `reserved ≤ on_hand`. Services never take reserved units (`on_hand − reserved ≥ qty`). |
| I3 | **FIFO.** Oldest `(received_on, id)` first, spanning lots (3 @ €10 + 2 @ €12 = €54.00). All or nothing: the plan is computed under the lock before any write. |
| I4 | `StockMovement` is append-only (trigger). Lots and damaged lots are never deleted (trigger). PROTECT FKs. |
| I5 | Global lock order (Concurrency). No deadlock with reversed variant sets. |
| I6 | **Idempotent writes:** `entry_key`, `expected_on_hand`, `expected_qty_left`, `expected_price`, `loaded_at`, notify `dedupe_key`, `get_or_create` in the hook. |
| I7 | **Movements reconcile:** `Σ on_hand_delta = on_hand` and `Σ damaged_delta = damaged` per variant (F13). |
| I8 | **Deleting variants.** A variant with stock history (lot, damaged lot, movement or purchase line) cannot be deleted (delete blocker + PROTECT). A variant whose only stock data is a zero `VariantStock` row deletes normally (CASCADE). A duplicated product gets an empty stock row and no lots. |

### Quality (D0008)
| # | Criterion |
|---|---|
| Q1 | Layers: `stock/models.py` (data + CHECKs), `services/*` (writes, locks, logs), `selectors/*` (reads, never write), `rules.py` (pure). Portal views in `apps/portal/stock/` only parse, call and render. No file over ~400 lines, no function over ~50. |
| Q2 | import-linter layers: `portal\|storefront > stock > catalogue > notify > shop > accounts > audit > core`. `catalogue` never imports `stock`. |
| Q3 | Fixed query counts on every GET (`django_assert_max_num_queries`). Lists do not grow with the number of rows, lots or variants. |
| Q4 | `ruff`, `ruff format --check`, `mypy`, `lint-imports`, `makemigrations --check` and `pytest` are all green. |
| Q5 | Tests isolate the hook registries with snapshot → clear → restore. A bare `clear_hooks()` no longer silently drops stock's registrations. |

### Mobile (D0009)
| # | Criterion |
|---|---|
| M1 | All new pages pass at 360 / 390 / 768 / 1280 px: no horizontal scroll, taps ≥ 44 px on touch, inputs ≥ 16 px on touch, no console errors. Compact mouse-desktop rules apply from 1024 px. |
| M2 | One column on phones. Sticky slim `.p-edithead` with Save as `button[form=…]`. Keyboards: qty `inputmode=numeric` with −/+ steppers (44 px), rate `inputmode=decimal` with `enterkeyhint=next`, date `type=date`, search `enterkeyhint=search`. Errors appear next to the field or line. |
| M3 | A double tap on Save never creates two purchases (`entry_key` + `portal.js` disable-on-submit). |
| M4 | A single-variant line takes 4 taps plus typing (Add product → result → qty → rate). Lists use the numbered pager + rows-per-page from 768 px and the phone scroll window below 768 px. |
| M5 | Lighthouse mobile **gate** on `/portal/purchases/new/` and `/portal/stock/`: Performance ≥ 85, Accessibility ≥ 90. |

## Approach (and rejected alternatives)
1. **Where `stock` sits:** between `portal|storefront` and `catalogue`.
   - It imports catalogue (models, `services.prices`), notify (`notify()`, a selector), shop (`get_settings`, `validators.normalize_phone`), accounts (actors), audit and core.
   - It calls notify **directly**, which is allowed because notify is a lower layer.
   - Catalogue reaches stock only through `catalogue.hooks`, registered in `StockConfig.ready()`.
   - The products-table column is registered by portal (`PortalConfig.ready()`), because stock cannot import portal.
2. **Split with plan-005:**
   - plan-004 owns `VariantStock` (including `reserved`, which stays 0 until plan-005) and the primitives `lock_stock`, `take_fifo`, `put_back` and `movements.record`.
   - plan-005 WP6 adds `StockReservation`, `OrderLineLot`, the `StockMovement.order_line` column, the `sale_out` kind, and `reserve / release / consume_fifo` in `apps/stock/services/reservations.py`. These use string FKs to `orders.OrderLine` (no Python import of orders), and the stock migration depends on `orders.0001`.
   - Why: those tables need an FK to a table that does not exist yet.
3. **Counter row + lots.** `VariantStock` (PK = `variant_id`) is the one lock row per variant and holds `on_hand / reserved / damaged`. Lots hold `qty_left`. I1 is enforced by services, by a **deferred constraint trigger** that only *checks* (never maintains), and by the F13 job. This answers data-model §13: service + DB check.
4. **Movements.** Each movement has two signed deltas (`on_hand_delta`, `damaged_delta`), so both buckets reconcile. There is one row per lot touched. `batch` (UUID) groups one action. A CHECK fixes the shape of each kind.
5. **FIFO order** is `(received_on, id)`, where `received_on` = purchase date. A backdated purchase therefore becomes older stock (its true age).
6. **Purchase edits are in-place corrections** (no void + re-enter). A lot is **used** when it has any movement other than `purchase_in / purchase_fix`.

   | Change | Rule |
   |---|---|
   | Header (supplier, invoice, note) | Always (within the permission rule) |
   | Date | Only while no lot of the purchase is used |
   | Line qty | New qty ≥ used qty (`qty_in − qty_left`). A decrease also needs `available ≥ decrease`. Writes a `purchase_fix` movement with the delta. |
   | Line unit cost | Allowed on any non-voided lot. Changes future FIFO cost only. Damaged lots and plan-005 `OrderLineLot` keep the cost copied when they were made. |
   | Remove a line / void the purchase | Only when the lot(s) are unused. Soft: `voided_at`, `qty_left = 0`, movement `purchase_fix` −qty. |
   | Variant of a line | Never changed: remove the line and add a new one. |

   Every edit is logged old → new. Stale forms get 409 (`loaded_at` = `Purchase.updated_at`, full-precision ISO).
7. **IVA mode** is frozen per purchase and per lot (Q23). It is never converted and never changed by an edit. Rates are compared only within the same mode, and costs show an "incl. / excl. IVA" label.
8. **Rate analysis is computed on read.** Nothing derived is stored, so it can never go stale after a typo fix.
   - "New" = the latest non-voided `purchase` lot of the variant. "Old" = the one before it **in the same IVA mode**. Adjustment lots are excluded.
   - Jump when `new ≥ old × 1.10` (`STOCK_RATE_JUMP_PCT`). Old cost 0 → jump with "—" instead of a percentage.
   - Suggested price = `price × new_cost / old_cost`, rounded half up to the cent (keeps the margin %). Shown only when the new cost is higher, a price exists and the old cost is > 0.
   - One tap goes through `catalogue.services.prices.set_variant_price` under an `expected_price` guard.
9. **Cost confidentiality by construction.** Public selectors use `.values()` / `.only()` without cost columns. Costed selectors are called only when `rules.can_see_*` is true. The `_line` fragment adds the "last rate" hint for the owner only.
10. **Alerts** run through `core.tick_registry` and the notify outbox with dedupe keys.
    - Recipients: active owners.
    - Hour: Django setting `STOCK_DIGEST_HOUR = 8`, in place of a `ShopSettings.low_stock_digest_hour` field. data-model §5 is updated to drop it from plan-005's list.
11. **Repair** puts units back into their **origin lot** (same cost, same FIFO age). Lot `source` is therefore `purchase | adjustment` only; the data-model `repair` source is dropped.
12. **Return to supplier** takes from that supplier's lots, oldest first. Each action writes one `SupplierCredit`, and its movements point at it (`SupplierCredit.damaged_lot` from data-model is replaced by `StockMovement.supplier_credit`).
13. **Hook isolation in tests.** `catalogue.hooks` gains `registered_hooks()` / `restore_hooks()`, and catalogue and portal fixtures do snapshot → clear → restore (as plan-017 A23 did for shop). `lock_stock` also creates missing rows, so a cleared hook can never break stock.
14. **UI reuse:**
    - From the portal shell: `.p-edithead`, `products/_field.html`, `MoneyField` (`apps/portal/catalogue/forms/products.py`), `combo.js`, `portal.js` disable-on-submit.
    - The generic phone scroll window in `catalogue.js` (`#p-more[data-scroll-window]` with `data-items`).
    - New: a small generic `numbered_pager()` in `apps/portal/stock/pager.py` and `static/portal/stock.js` (lines, stepper, find sheet, Enter → next line, display-only totals).
    - No DRF: HTMX fragments are enough (D0001).

**Rejected:**
- (a) Weighted average cost (D0003).
- (b) on_hand computed from lots with no counter row: no single lock row, and slow lists.
- (c) A trigger that *maintains* the counters: it hides bugs and bypasses the lock order.
- (d) StockReservation / OrderLineLot now, with a bare `order_line_id` bigint: a later type change on a stock table, and no referential integrity.
- (e) Stored `prev_unit_cost` / `rate_jump` columns: stale after edits.
- (f) Edit = void + re-enter: movement noise and lost FIFO age.
- (g) An IVA toggle per purchase: mixing modes by mistake.
- (h) Recording `repair` as a new lot: duplicates history and changes the cost.
- (i) Re-authentication on adjustments: too slow on phones; the risk is covered by the owner-only rule and the audit log (reviewer item 10).

## Work packages (non-overlapping files)
**Build A:** WP1 → WP2 → WP3 → WP4; WP5 any time.
**Build B:** WP6 → (WP7 ∥ WP8) → WP9.
Each build has its own review / fix loop and `/checkpoint`.

| WP | Files (C create / M modify) | Content |
|---|---|---|
| **WP1 Stock core** (A) | **C** `apps/stock/{__init__,apps,models,errors,rules,catalogue_hooks}.py`, `services/{__init__,_common,locks,fifo,movements}.py`, `migrations/{__init__,0001_initial,0002_db_guards,0003_backfill_variant_stock}.py`, `tests/{__init__,conftest,test_models,test_db_guards,test_rules,test_locks_fifo,test_catalogue_hooks}.py` · **M** `config/settings/base.py` (`apps.stock` after `apps.catalogue`; `STOCK_*` settings), `.importlinter`, `tests/test_architecture.py`, `apps/catalogue/hooks.py` (+`registered_hooks`, `restore_hooks`), `apps/catalogue/tests/conftest.py`, `apps/catalogue/tests/test_services_options.py`, `apps/portal/tests/catalogue_fixtures.py`, `apps/portal/tests/test_catalogue_products.py` (snapshot/restore) | All models and errors (incl. Build B's), triggers, backfill, primitives, pure rules, variant-created hook, delete blocker |
| **WP2 Suppliers & purchases domain** (A) | **C** `apps/stock/services/{suppliers,purchases,purchase_edit}.py`, `selectors/{__init__,stock,purchases,suppliers}.py`, `tests/{test_services_suppliers,test_services_purchases,test_purchase_edit,test_selectors,test_races_purchases}.py` | Receive, edit, void, supplier CRUD; stock list / card / lots / movements selectors (public + costed); `available_for`, `annotate_product_stock` |
| **WP3 Portal screens A** (A) | **C** `apps/portal/stock/{__init__,forms,pager,texts,urls,columns,views_stock,views_purchases,views_suppliers}.py`; `templates/portal/stock/{list,_rows,_more,card,_numbers,_lots,_moves,moves}.html`; `templates/portal/purchases/{list,_rows,form,_line,_find,_supplier_field,detail,void}.html`; `templates/portal/suppliers/{list,_rows,form,_quick}.html`; `templates/portal/products/cells/stock.html`; `static/portal/{stock.css,stock.js}`; `apps/portal/tests/{test_stock_pages,test_purchase_pages,test_supplier_pages}.py` · **M** `apps/portal/urls.py` (include before the catch-all), `apps/portal/menu.py` (paths: stock, purchases, suppliers, new-purchase), `apps/portal/apps.py` (`ready()` → `columns.register()`), `apps/portal/selectors.py` (REGISTRY + DEFAULTS `stock.per_page`, `purchases.per_page`), `apps/portal/tests/test_portal.py` (only if an assertion relies on the old placeholders) | F2–F7, F14 (A) |
| **WP4 e2e + IT** (A) | **C** `tests/e2e/test_stock_ui.py` (E1–E5) · **M** `locale/it/LC_MESSAGES/django.po` (+ `.mo` via polib) | — |
| **WP5 Docs** (A) | **M** `docs/architecture/data-model.md` (§4 refined as below, §5 drop `low_stock_digest_hour`, §13 answered), `docs/architecture/process-flows.md` (§8 edit/void, §16 tasks), `docs/plan-005/plan.md` (WP6 rewritten per Approach 2; O3 and Data: `ProductStock` → `VariantStock`, product-id → variant-id lock order, uses `lock_stock` / `take_fifo`), `docs/decisions/0003-inventory-costing-fifo.md` (note: per variant, `received_on`, see plan-004), `docs/ROADMAP.md` (plan-004 row status) | — |
| **WP6 Adjustments, damaged, pricing domain** (B) | **C** `apps/stock/services/{adjustments,damaged,pricing}.py`, `selectors/{adjustments,rates,alerts}.py`, `tests/{test_services_adjustments,test_services_damaged,test_rates,test_pricing,test_alerts_selectors,test_races_adjust}.py` | F8–F12 domain |
| **WP7 Jobs** (B) | **C** `apps/stock/{tasks,checks}.py`, `templates/notify/low_stock_digest/{email.html,email.txt,email_subject.txt,telegram.txt}`, `templates/notify/stock_check/{same four}`, `apps/stock/tests/{test_tasks,test_checks}.py`, `apps/notify/tests/test_dedupe_selector.py` · **M** `apps/stock/apps.py` (register tasks), `apps/notify/selectors.py` (+`dedupe_key_exists(key)`) | F12 digest, F13 check |
| **WP8 Portal screens B** (B) | **C** `apps/portal/stock/{forms_adjust,views_adjust,views_damaged,views_rates}.py`; `templates/portal/adjustments/{list,_rows,form}.html`; `templates/portal/damaged/{list,_rows,mark,action}.html`; `templates/portal/stock/_rates.html`; `apps/portal/tests/{test_adjustment_pages,test_damaged_pages,test_rate_panel}.py` · **M** `apps/portal/stock/{urls,texts,views_stock,views_purchases}.py`, `templates/portal/stock/{card,list,_rows}.html`, `templates/portal/purchases/detail.html`, `static/portal/{stock.css,stock.js}`, `apps/portal/menu.py` (paths: adjustments, damaged) | F8–F11, F14 (B) |
| **WP9 e2e + IT** (B) | **M** `tests/e2e/test_stock_ui.py` (E6–E9), `locale/it/LC_MESSAGES/django.po` (+ `.mo`) | — |

### Contracts
```python
# apps/stock/errors.py  (portal mapping: PermissionDeniedError 403, ValidationFailed 422 (.errors), all else 409)
StockError(message, *, reasons) > PermissionDeniedError | ValidationFailed(errors) | StaleEditError
  | ShortStockError(variant_id, available) | LockedError (window closed / lot used / voided)
  | DuplicateEntryError (entry_key of another user)

# apps/stock/services/locks.py  (inside transaction.atomic; ONE call per transaction with the full id set)
def lock_stock(variant_ids: Iterable[int]) -> dict[int, VariantStock]
    # SELECT ... FOR UPDATE ORDER BY variant_id; missing rows inserted (ON CONFLICT DO NOTHING) then locked;
    # a variant that no longer exists -> ValidationFailed({"variant": [...]})

# apps/stock/services/fifo.py  (caller holds lock_stock for the variant)
@dataclass(frozen=True)
class Taken: lot_id: int; qty: int; unit_cost: Decimal; cost_includes_vat: bool
def take_fifo(stock: VariantStock, qty: int, *, supplier_id: int | None = None) -> list[Taken]
    # locks the variant's lots with qty_left > 0 ORDER BY received_on, id FOR UPDATE; plans; then writes;
    # lowers lot.qty_left and stock.on_hand. Short -> ShortStockError, nothing written.
    # Never reads or changes `reserved` (adjustments check available; plan-005 consume moves reserved itself).
def put_back(stock: VariantStock, lot_id: int, qty: int) -> None   # same lot; qty_left + qty <= qty_in

# apps/stock/services/movements.py
def record(*, kind: str, variant_id: int, on_hand_delta: int, damaged_delta: int, batch: UUID, user: Actor,
           lot_id=None, damaged_lot_id=None, purchase_line_id=None, supplier_credit_id=None,
           reason: str = "", note: str = "") -> StockMovement

# apps/stock/services/suppliers.py
create_supplier(*, actor, name, phone="", email="", vat_no="", notes="") -> Supplier
quick_supplier(*, actor, name) -> Supplier                    # existing active same-name supplier is returned
update_supplier(supplier_id, *, actor, loaded_at, name, phone, email, vat_no, notes) -> Supplier
set_supplier_active(supplier_id, active: bool, *, actor) -> Supplier   # owner

# apps/stock/services/purchases.py / purchase_edit.py
@dataclass(frozen=True)
class LineInput: variant_id: int; qty: int; unit_cost: Decimal
@dataclass(frozen=True)
class LineEdit: line_id: int | None; variant_id: int; qty: int; unit_cost: Decimal; remove: bool = False
receive_purchase(*, actor, entry_key: UUID, supplier_id: int | None, date: date, invoice_ref: str = "",
                 note: str = "", lines: Sequence[LineInput]) -> tuple[Purchase, bool]   # (purchase, created)
update_purchase(purchase_id, *, actor, loaded_at, supplier_id, date, invoice_ref, note,
                lines: Sequence[LineEdit]) -> Purchase     # every existing non-voided line must be present
void_purchase(purchase_id, *, actor, loaded_at, reason) -> Purchase

# Build B
adjust_stock(*, actor, variant_id, mode: Literal["count", "add", "remove", "supplier"], expected_on_hand: int,
             note: str, qty: int | None = None, counted: int | None = None, reason: str = "",
             unit_cost: Decimal | None = None, supplier_id: int | None = None,
             credit_amount: Decimal | None = None) -> UUID   # batch
mark_damaged(*, actor, variant_id, qty, expected_on_hand, note) -> list[DamagedLot]
write_off(damaged_lot_id, *, actor, qty, expected_qty_left, note) -> UUID
repair(damaged_lot_id, *, actor, qty, expected_qty_left, note) -> UUID
damaged_to_supplier(damaged_lot_id, *, actor, qty, expected_qty_left, supplier_id, credit_amount, note) -> SupplierCredit
apply_suggested_price(variant_id, *, actor, price: Decimal, expected_price: Decimal | None) -> Variant

# selectors (read only)
stock.available_for(variant_ids) -> dict[int, int]                    # plan-003 / plan-005
stock.annotate_product_stock(qs: QuerySet[Product]) -> QuerySet[Product]   # + stock_available, stock_low
stock.stock_list(*, q, category, show, sort) -> QuerySet[Variant]     # public, no cost columns
stock.stock_values(variant_ids) -> dict[int, Decimal]; stock.stock_totals() -> StockTotals   # owner
stock.stock_card(variant_id) -> StockCard | None; stock.lots_public(variant_id); stock.lots_with_cost(variant_id)
stock.movements(variant_id) -> QuerySet[StockMovement]                # public fields; notes owner-only in view
purchases.purchase_list(*, q, supplier_id, author_id); purchases.purchase_detail(purchase_id)
purchases.lines_public(purchase_id); purchases.lines_with_cost(purchase_id); purchases.history(purchase_id)
purchases.find_variants(q, limit=20); purchases.recent_variants(user, limit=8)
purchases.last_supplier_for(user) -> Supplier | None; purchases.last_unit_cost(variant_id) -> LastCost | None  # owner
suppliers.supplier_list(*, q, include_inactive); suppliers.supplier_detail(supplier_id)
rates.rate_change(variant_id) -> RateChange | None; rates.rate_jumps(since: date) -> list[RateJump]       # owner
alerts.low_stock(limit=None) -> list[LowRow]; alerts.low_stock_count() -> int
adjustments.adjustment_list(); adjustments.damaged_list(); adjustments.at_risk_total()

# apps/stock/rules.py (pure)
edit_window_open(created_by_id, created_at, user, now) -> bool
can_see_purchase_costs(created_by_id, created_at, user, now) -> bool    # owner, or author inside the window
margin_pct(price, cost) -> Decimal | None
suggested_price(price, old_cost, new_cost) -> Decimal | None
is_rate_jump(old_cost, new_cost, pct) -> bool

# apps/stock/catalogue_hooks.py (registered in StockConfig.ready())
on_variant_created(variant) -> None            # VariantStock get_or_create (zeros)
variants_in_use(variant_ids) -> list[str]      # locks their VariantStock rows FOR UPDATE, then checks history

# apps/stock/checks.py (open/closed: plan-005 registers the reservation check)
register_check(fn: Callable[[], list[str]]) -> None; run_checks() -> list[str]
```

### Routes (staff = owner + staff; anonymous → 302 login; customer → 403)
| Method | Path (name) | Who | Request | Responses |
|---|---|---|---|---|
| GET | `/portal/stock/` (`stock_list`) | staff | `q`, `cat`, `show=low\|out\|never\|rate_up`(owner), `sort=name\|available\|-available\|-value`(owner), `page` | 200 |
| GET | `/portal/stock/v/<id>/` (`stock_card`) | staff | — | 200 · 404 |
| GET | `/portal/stock/v/<id>/movements/` (`stock_moves`) | staff | `page` | 200 · 404 |
| POST | `/portal/stock/v/<id>/price/` (`stock_price`) (B) | owner | `price`, `expected_price` | 302 · 409 stale · 422 |
| POST | `/portal/stock/per-page/` (`stock_per_page_pref`) | staff | `key` ∈ {stock, purchases}, `per_page`, `next` | 302 · 400 |
| GET | `/portal/purchases/` (`purchase_list`) | staff | `q`, `supplier`, `mine=1`, `page` | 200 |
| GET/POST | `/portal/purchases/new/` (`purchase_new`) | staff | `entry_key`, `supplier`, `date`, `invoice_ref`, `note`, lists `variant[]`, `qty[]`, `unit_cost[]` | 200 · 302 detail ("Saved" / "Already saved") · 409 · 422 (lines kept) |
| GET | `/portal/purchases/find/` (`purchase_find`) | staff | `q` (≤ 60) | 200 fragment |
| GET | `/portal/purchases/line/` (`purchase_line`) | staff | `variant` | 200 fragment · 404 |
| GET | `/portal/purchases/<id>/` (`purchase_detail`) | staff | — | 200 · 404 |
| GET/POST | `/portal/purchases/<id>/edit/` (`purchase_edit`) | owner; author ≤ 24 h | header fields + `loaded_at`, lists `line_id[]`, `variant[]`, `qty[]`, `unit_cost[]`, `remove[]` | 200 · 302 · 403 · 409 stale/locked · 422 |
| GET/POST | `/portal/purchases/<id>/void/` (`purchase_void`) | owner; author ≤ 24 h | `reason`, `loaded_at` | 200 confirm · 302 · 403 · 409 · 422 |
| GET | `/portal/suppliers/` (`supplier_list`) | staff | `q`, `inactive=1` (owner), `page` | 200 |
| GET/POST | `/portal/suppliers/new/` (`supplier_new`) | staff | `name`, `phone`, `email`, `vat_no`, `notes` | 302 · 422 |
| POST | `/portal/suppliers/quick/` (`supplier_quick`) | staff | `name` (hx-post) | 200 `_supplier_field` with the supplier selected · 422 |
| GET/POST | `/portal/suppliers/<id>/` (`supplier_edit`) | staff | fields + `loaded_at` | 302 · 404 · 409 · 422 |
| POST | `/portal/suppliers/<id>/active/` (`supplier_active`) | owner | `active=0\|1` | 302 |
| GET | `/portal/adjustments/` (`adjustment_list`) (B) | owner | `page` | 200 |
| GET/POST | `/portal/adjustments/new/` (`adjustment_new`) (B) | owner | `variant`, `mode`, `qty`\|`counted`, `expected_on_hand`, `reason`, `note`, `unit_cost`, `supplier`, `credit_amount` | 302 · 409 stale/short · 422 |
| GET | `/portal/damaged/` (`damaged_list`) (B) | staff | `page` | 200 |
| GET/POST | `/portal/damaged/new/` (`damaged_new`) (B) | owner | `variant`, `qty`, `expected_on_hand`, `note` | 302 · 409 · 422 |
| GET/POST | `/portal/damaged/<lot_id>/<action>/` (`damaged_action`) (B) | owner | `action` ∈ write-off\|repair\|supplier; `qty`, `expected_qty_left`, `note`, `supplier`, `credit_amount` | 302 · 404 · 409 · 422 |

Full-page forms post to an explicit `action` URL. HTMX is used only for find, line, quick supplier, the list swaps and the products table cell. Fragment GETs have no side effects.

### Validation rules
| Field | Rule |
|---|---|
| supplier.name | required, ≤ 120, single line; UNIQUE `Lower(name)` |
| supplier.phone / email | optional; `shop.validators.normalize_phone` / Django validator, lower-cased |
| supplier.vat_no | optional, ≤ 20, spaces and dots removed, `^[A-Z0-9]+$` (foreign suppliers allowed, no checksum) |
| supplier.notes | ≤ 500 |
| purchase.date | today − 365 ≤ date ≤ today (Europe/Rome) |
| purchase.supplier | optional; must be active (an inactive one is kept only if unchanged on edit) |
| invoice_ref / note | ≤ 60 single line / ≤ 500 |
| lines | 1–100 (`STOCK_PURCHASE_MAX_LINES`); variant exists; one line per variant per purchase; posted lists of equal length (else 422 "form incomplete") |
| qty | integer 1–99,999 |
| unit_cost | `MoneyField` / `parse_money` (`1,240` refused); 0.00 ≤ x < 100,000.00; 0 allowed with a "free?" hint |
| void reason, adjustment / damaged note | required, 3–300 characters |
| adjust remove / damaged qty | 1–99,999 and ≤ available (`on_hand − reserved`) |
| adjust count | counted 0–99,999 and ≠ on_hand; down → like remove, up → like add |
| adjust add unit_cost | required, same bounds; prefilled from `last_unit_cost` |
| credit_amount | 0.00 ≤ x < 10^8; prefilled = Σ cost of the units taken |
| damaged action qty | 1 ≤ qty ≤ damaged lot `qty_left` |
| one-tap price | > 0; `catalogue.services.prices.check_price_pair` (a compare-at price ≤ new price → 422 "edit it on the product page") |

## Data / migrations
```text
stock.Supplier: name(120, CHECK not blank, UNIQUE Lower(name) stk_supplier_name_ci), phone(20), email, vat_no(20),
  notes(500), active(true), created_by FK User PROTECT null (null = SYSTEM), created_at, updated_at(auto_now; stamp)
stock.Purchase: supplier FK PROTECT null, date (date), invoice_ref(60), note(500),
  rates_include_vat bool (copied from ShopSettings at entry; never edited),
  entry_key uuid UNIQUE, created_by FK User PROTECT null, created_at, updated_at(auto_now; stale stamp),
  voided_at null, voided_by FK User PROTECT null, void_reason(300)
  CHECK (voided_at IS NULL) = (voided_by IS NULL); CHECK voided_at IS NULL OR void_reason ~ '\S'
  INDEX (-date, -id), (created_by, -created_at), (supplier, -date)
stock.PurchaseLine: purchase FK PROTECT, variant FK catalogue.Variant PROTECT, position smallint,
  qty int CHECK 1..99999, unit_cost numeric(10,2) CHECK 0 <= x < 100000, voided_at null
  partial UNIQUE (purchase, variant) WHERE voided_at IS NULL; INDEX (variant)
stock.StockLot: variant FK PROTECT, purchase_line OneToOne PROTECT null, source purchase|adjustment,
  received_on date, qty_in int > 0, qty_left int, unit_cost numeric(10,2) >= 0, cost_includes_vat bool,
  voided_at null, created_at
  CHECK 0 <= qty_left <= qty_in; CHECK (source='purchase') = (purchase_line IS NOT NULL);
  CHECK voided_at IS NULL OR qty_left = 0
  INDEX stk_lot_fifo (variant, received_on, id) WHERE qty_left > 0
  INDEX stk_lot_hist (variant, source, -received_on, -id)
stock.VariantStock: variant OneToOne CASCADE primary_key (related_name "stock"),
  on_hand / reserved / damaged int default 0, CHECK each >= 0, CHECK reserved <= on_hand, updated_at
stock.DamagedLot: variant FK PROTECT, lot FK StockLot PROTECT (origin, NOT NULL), source stock|return,
  qty_in > 0, qty_left CHECK 0..qty_in, unit_cost numeric(10,2) >= 0 (copied), cost_includes_vat (copied),
  note(300), created_by FK PROTECT null, created_at; INDEX (variant) WHERE qty_left > 0, INDEX (-created_at)
stock.SupplierCredit: supplier FK PROTECT, amount numeric(10,2) CHECK 0 <= x < 10^8, note(300),
  created_by FK PROTECT null, created_at
stock.StockMovement (append-only): variant FK PROTECT, kind, on_hand_delta int, damaged_delta int,
  lot / damaged_lot / purchase_line / supplier_credit FK PROTECT null, batch uuid, reason(20), note(300),
  user FK User PROTECT null (null = SYSTEM), at (default now)
  CHECK stk_move_shape:
    purchase_in      oh>0,  dm=0, lot, purchase_line
    purchase_fix     oh<>0, dm=0, lot, purchase_line
    adjust_in        oh>0,  dm=0, lot
    adjust_out       oh<0,  dm=0, lot
    damaged_in       oh<0,  dm=-oh, lot, damaged_lot
    write_off        oh=0,  dm<0, damaged_lot
    repair_in        dm<0,  oh=-dm, lot, damaged_lot
    supplier_return  supplier_credit and ((oh<0, dm=0, lot) or (oh=0, dm<0, damaged_lot))
  (plan-005 adds sale_out, plan-012 return_in / return_damaged by replacing this CHECK in their migrations)
  INDEX (variant, -at), (kind, -at), (batch)
```
| Migration | Content |
|---|---|
| `stock/0001_initial` | Generated. Depends on `catalogue.0001_initial` and the user model. |
| `stock/0002_db_guards` | RunSQL; the reverse drops everything. (1) `BEFORE UPDATE OR DELETE` on `stock_stockmovement` → raise (copy of the audit trigger). (2) `BEFORE DELETE` on `stock_stocklot` and `stock_damagedlot` → raise. (3) Function `stock_check_variant(v)`: compares `on_hand` with Σ `qty_left` of lots and `damaged` with Σ `qty_left` of damaged lots (a missing row counts as 0), raises `integrity_constraint_violation` on any difference. Fired by `CREATE CONSTRAINT TRIGGER … AFTER INSERT OR UPDATE … DEFERRABLE INITIALLY DEFERRED FOR EACH ROW` on `stock_stocklot`, `stock_damagedlot` and `stock_variantstock`. TRUNCATE (test flush) is not affected. |
| `stock/0003_backfill_variant_stock` | RunPython: one zero row per existing variant (`bulk_create(ignore_conflicts=True)`); reverse is a no-op. |

- **No destructive migration.** The backfill is additive.
- No change to catalogue, shop, notify or portal models. `apps/portal/selectors.py` only gets new preference keys.
- Run on the local dev and e2e DBs only. Ask before any shared DB.

**Settings** (`config/settings/base.py`): `STOCK_PURCHASE_EDIT_HOURS = 24`, `STOCK_RATE_JUMP_PCT = 10`, `STOCK_DIGEST_HOUR = 8`, `STOCK_DIGEST_MAX_LINES = 30`, `STOCK_PURCHASE_MAX_LINES = 100`, `STOCK_PURCHASE_MAX_AGE_DAYS = 365`.

## Concurrency design
**Global lock order** (written into plan-005 by WP5):
1. One document row: Order (plan-005), or Purchase, or none.
2. `VariantStock` rows in ascending `variant_id`, through **one** `lock_stock()` call with the full id set (purchase edit = old + new variants).
3. `StockLot` rows of those variants, ordered `(variant_id, received_on, id)`, only inside `take_fifo` / `put_back` / the edit service.
4. `DamagedLot` rows in ascending id.
5. Provider rows (offer lines, coupon uses: plan-005 / 010 / 011).

**Rules:**
- A lot is never locked without its `VariantStock` lock.
- The Variant row (price) is locked only by `apply_suggested_price`, which takes no stock locks.
- Catalogue delete: Product lock → the blocker locks `VariantStock` (step 2). No stock flow takes a Product lock, so there is no cycle.
- `receive_purchase` vs `delete_variant`:
  - Whoever gets the `VariantStock` lock first wins.
  - If the delete wins, `lock_stock` finds the variant gone → 422 "a product in this purchase was deleted".
  - If the purchase wins, the blocker then sees the lot → InUseError.
- **Actor re-check** (S1) runs after the locks.
- **FIFO:** `take_fifo` reads every candidate lot under the lock, builds the plan, checks Σ ≥ qty, then writes. A short plan raises before any write, and the transaction rolls back.
- **Idempotency:**
  - `entry_key` UNIQUE. A lost race is caught in a savepoint, the row is re-read and `(purchase, False)` is returned, scoped to the author.
  - Adjustments and damaged actions carry `expected_on_hand` / `expected_qty_left`, so a repeated POST is a 409 and never a second write.
  - Purchase and supplier edits carry `loaded_at`.
  - Digest and alerts use `dedupe_key` (`low-stock:<YYYY-MM-DD>:<user_id>`, `stock-check:<YYYY-MM-DD>:<owner_id>`).
- **Negative stock is impossible:** service checks under the lock + CHECKs + the deferred invariant trigger.
- **Tests:** `apps/stock/tests/conftest.py` has an autouse fixture that runs `SET CONSTRAINTS ALL IMMEDIATE` at teardown (skipped when the transaction is already aborted), so the deferred trigger also fires in rolled-back tests.

## UI (phone layout first, at 360 px)
**Shared:**
- Sticky slim `.p-edithead` (back, title, primary action as `button[form=…]`); cards in one column; fields through `portal/products/_field.html`.
- Owner-only blocks are not rendered at all for staff (no hidden HTML).
- Lists: from 768 px a data grid + numbered pager + rows-per-page; below 768 px cards + the scroll window (`templates/portal/stock/_more.html`, `data-items`, `data-keep="100"`; reuses `catalogue.js`, which is included on these pages).
- Amounts use `format_eur`.
- Desktop: two columns from 1024 px where useful.

| Page | Phone layout | States |
|---|---|---|
| **Stock list** | Search bar; chips row (All · Low · Sold out · Never stocked · owner: Rate up (B)); category combo. Card per variant: thumb 48, name + variant label, SKU; right side a big **available** number with a Low / Sold out pill; small line "on hand 12 · reserved 2 · damaged 1"; owner: "value €123.00" and in B "rate ↑20 %". Owner header card: stock value total (+ "mixed IVA" marker). | Empty: "No products yet" / "Nothing matches" with a clear-filters link · loading spinner on the scroll window · query caps |
| **Stock card** | Head: product name; owner actions (B): Adjust, Damaged. Variant chips (when > 1). 2×2 number tiles (Available, Reserved, On hand, Damaged). "Reorder level 3 · Edit". Owner (B): **Rate change** card = 3-column table (label · Old · New: unit cost, change %, selling price, profit / unit, margin, qty left), suggested price input (prefilled) + big "Set price" button. Lots: cards (date · supplier · source, qty left / in, owner: unit cost + IVA chip, "voided"). Movements: last 20 (date, kind label, ±qty, who, link to the purchase) + "All movements" → `stock_moves`. | Never stocked: "No purchases yet. + New purchase" · no price: "Set a price on the product page" · not comparable: "IVA mode changed" · 409 price stale banner · 422 under the input |
| **New / Edit purchase** | Card "Supplier & date": supplier combo + "+ New" (opens the `_quick` sheet), date; hint chip "Type rates incl. IVA" / "excl. IVA"; collapsible "Invoice no. & note". Lines: one card each (name + variant, SKU, ✕ remove 44 px; row: qty stepper [−][3][+] · "Rate €" field; small "≈ €30.00"). Big dashed "+ Add product" tile after the lines; display-only total. Save in the top bar. Edit page: per line "3 used: minimum 3"; date read-only when a lot is used; "Remove" disabled on used lines; "Editable until 14:05" for the author. | Empty: only the dashed tile · 422: banner + errors on the field or line, lines kept · 409 stale (`_stale` banner, values kept) / locked (reason) · Save disabled while busy · after save: detail with "Saved: 3 lines, 24 pcs" and "New purchase (same supplier)" |
| **Find sheet** (inside the purchase form; also used by Adjustments and Damaged in B) | Full-screen sheet, search autofocus, `hx-get` `input changed delay:300ms`. Empty query → "Recent" (last 8 bought). Result row: thumb, name, SKU, "offline" pill; a single-variant product row is one button; a multi-variant product shows variant chips (44 px). Tap → line appended (`hx-swap=beforeend`), sheet closes, qty focused. Enter in a rate field opens the sheet (never submits). | "Type 2+ letters" · "No product found" · spinner |
| **Purchase detail** | Header card (date, supplier tap-to-call, invoice, by whom, IVA mode, voided badge + reason). Line cards (name, variant, qty; when allowed: rate, line total; owner (B): "+20 % vs last lot" badge). Total (when allowed). Actions: Edit, Void, New purchase same supplier. Owner: History (log lines). | Staff after 24 h: no money anywhere · voided: actions hidden |
| **Void confirm** | `.p-confirm`: what goes back (per line qty), reason textarea, stacked buttons | 409 "stock already used" with lines · 422 no reason |
| **Purchases list** | Search, supplier combo, "Mine" chip. Cards: date · supplier, "3 lines · 24 pcs", by whom; total for the owner and for own rows ≤ 24 h; voided badge. | Empty: "No purchases yet. + New purchase" |
| **Suppliers list / form** | "+ New supplier". Cards: name, phone (tap to call), purchases count, last purchase date; inactive greyed (owner filter). Form: Name, Phone (`tel`), Email, VAT no., Notes; owner: Active switch; last 5 purchases; owner (B): credits list. | 422 duplicate name · 409 stale |
| **Adjustments** (B) | List cards: date, product / variant, kind + reason, big ±qty, note, by whom. New: product picker (find sheet) → current numbers → radio cards (Count · Add · Remove · Return to supplier) → fields per mode (counted / qty / unit cost / supplier + credit) → note → Save. | 409 "stock changed since you opened this" · 409 short ("2 are reserved") · 422 |
| **Damaged** (B) | Owner header "At risk €X". Cards: product / variant, qty left / in, source, date, owner: at-risk €. Owner buttons per card: Write off · Repair · To supplier (each a small form page with qty, note, supplier + credit). "Mark damaged" button → picker + qty + note. | Empty: "No damaged stock" · 409 stale · 422 |
| **Products table** | `stock` cell: available number + Low / Sold out pill; on phones folded into the main row line. | — |

Phone shell: the bottom bar "Stock" opens the stock list; "+ → New purchase" opens the purchase form. The purchase form is the main phone screen, so Lighthouse runs on it.

## Permissions matrix
| Action | Owner | Staff |
|---|---|---|
| Stock list, stock card, lots and movements (quantities) | ✔ | ✔ |
| Stock value, lot costs, rate panel, rate jumps, last-rate hint, adjustment notes | ✔ | — |
| New purchase | ✔ | ✔ |
| See rates / totals of a purchase | all | own, ≤ 24 h after creation |
| Edit / void a purchase (stock rules apply) | any, any time | own, ≤ 24 h |
| Suppliers: view, create, edit, quick add | ✔ | ✔ |
| Supplier deactivate / reactivate, supplier credits | ✔ | — |
| Adjustments (count / add / remove / return to supplier) | ✔ | — |
| Damaged: view list (quantities) | ✔ | ✔ |
| Mark damaged, write off, repair, damaged to supplier, see at-risk € | ✔ | — |
| One-tap price update | ✔ | — |
| Low-stock digest | ✔ | ✔ (decided 2026-12-12) |
| Stock check (drift) alerts | ✔ | — |

## Audit logging (one ActivityLog row per write; never PII)
| action | object_type / id | data |
|---|---|---|
| `stock.purchase_created` | `stock.purchase` / id | supplier_id, date, rates_include_vat, lines `[{variant_id, sku, qty, unit_cost}]` |
| `stock.purchase_updated` | same | `changes {field: [old, new]}`, lines `{added, removed, changed: {line_id: {qty: [o, n], unit_cost: [o, n]}}}` |
| `stock.purchase_voided` | same | line count, qty total (reason stays on the row) |
| `stock.supplier_created / _updated / _deactivated / _reactivated` | `stock.supplier` / id | `fields` (names only) |
| `stock.adjusted` (B) | `stock.variant` / variant_id | sku, mode, reason, delta, on_hand before → after, batch, lots `[{lot_id, qty}]`, credit_id |
| `stock.damaged_marked / written_off / repaired / damaged_to_supplier` (B) | `stock.variant` / variant_id | sku, qty, damaged_lot_ids, batch, credit_id, `loss` (write-off only, qty × unit_cost) |
| price change (B) | logged by catalogue as `catalogue.price_changed` | — |

The activity log page and the purchase "History" are owner-only. Staff never see `stock.*` rows.

## i18n (IT / EN)
- Every label, message, chip, pill, movement-kind label and notify template goes through gettext / `{% translate %}`.
- Service messages use `gettext_noop` and are translated in `apps/portal/stock/texts.py` (same pattern as `shopsettings/texts.py`).
- Digest and alert content is rendered in each recipient's language by notify.
- The IT `.po` and `.mo` are built with polib (no gettext on this PC). Amounts are always English with € (`format_eur`).

## Risks
- **Security:**
  - Cost leak to staff (S2): split selectors, SQL test and HTML tests with a unique cost string.
  - Staff edit window bypass: re-checked under the lock with server time.
  - `entry_key` IDOR (S5).
  - Owner session misuse on adjustments: no re-auth (accepted). Audited.
  - Supplier free text: autoescape.
  - Telegram digest holds product names only.
- **Integrity:**
  - Drift: deferred trigger + job.
  - Deadlocks: one lock order, a single `lock_stock` call.
  - Edits after use: the rules in Approach 6.
  - A unit-cost fix does not rewrite damaged-lot or past sale costs (frozen by design; documented).
  - IVA modes are never mixed in comparisons; the stock value is marked "mixed".
- **Performance:**
  - Stock list = 1 joined query + count; owner values = 1 aggregate query for the page ids.
  - Trigger = 2 small SUMs per changed row, using the variant indexes.
  - Products table: one correlated subquery added, no extra queries.
  - Digest: 1 query per run. The task is cheap before the hour (dedupe check only).
- **Compatibility:**
  - Menu URLs are unchanged.
  - Catalogue and portal test fixtures change to snapshot/restore.
  - The deferred trigger makes any future code that touches lots without the counters fail at commit. This is intended; plan-005 / 012 must use the primitives.
  - plan-005 v2.1 must rename `ProductStock` → `VariantStock` and lock by variant id (WP5 edits it).
  - The data-model `repair` lot source and `SupplierCredit.damaged_lot` are replaced (WP5).
- **Library:** context7 was not available to the architect. To check during the build:
  - PostgreSQL `CREATE CONSTRAINT TRIGGER … DEFERRABLE INITIALLY DEFERRED` and `SET CONSTRAINTS ALL IMMEDIATE`.
  - Django 6.1 `bulk_create(ignore_conflicts=True)`, `select_for_update()` ordering, partial `UniqueConstraint(condition=…)`, `Lower()` unique.
  - Covered by tests T1–T2.
- **Other:** pre-launch the demo variants have no lots, so they are "never stocked" and stay out of the digest.

## Verification
**Unit / integration, Build A** (`apps/stock/tests`, `apps/portal/tests`, `tests/test_architecture.py`):

- **T1 Model constraints:** every CHECK and UNIQUE (qty_left bounds, counters ≥ 0, `reserved ≤ on_hand`, unit cost bounds, supplier name case-insensitive, partial unique purchase/variant, lot source ⇔ purchase_line, every movement kind shape, void fields).
- **T2 DB guards:**
  - UPDATE and DELETE on a movement → error; DELETE on a lot / damaged lot → error.
  - A lot created without a counter change → error at `SET CONSTRAINTS ALL IMMEDIATE`; the service path passes.
- **T3 Hooks:**
  - `add_variant` creates one zero `VariantStock`; `duplicate_product` gives empty rows and copies no lots.
  - The backfill function creates one row per variant and is idempotent.
  - Blocker: a variant with a lot / movement / purchase line is refused with a reason; a zero-only variant deletes (row cascades); `delete_product` behaves the same.
  - The registry snapshot/restore works.
- **T4 `lock_stock`:** sorted, creates missing rows, refuses a deleted variant.
- **T5 FIFO:**
  - `(received_on, id)` order, including a backdated lot.
  - Spanning 3 @ €10 + 2 @ €12 → `[(L1, 3), (L2, 2)]` and cost €54.00.
  - Short → ShortStockError and nothing changed.
  - Voided lots skipped; supplier filter; `put_back` bound to `qty_in`.
- **T6 `receive_purchase`:**
  - Lots, counters and `purchase_in` movements; IVA mode copied in both settings states.
  - Owner and staff allowed; None, customer and inactive refused; actor deactivated after the request started → refused.
  - Bounds: lines, qty, cost (`Decimal` only; float → TypeError), date window, duplicate variant, inactive supplier.
  - `entry_key` repeat by the same user → same purchase; another user → DuplicateEntryError.
  - Audit row content.
- **T7 `update_purchase`:**
  - Author at 23:59:59 → ok; at 24:00:00 → LockedError; other staff → PermissionDenied; owner after 30 days → ok.
  - Stale → 409.
  - Qty below used → 422; decrease into reserved → 409 (set `reserved` directly in the test).
  - Remove a used line → 409; date change with a used lot → 409.
  - Cost change on a used lot by the owner → logged old → new.
  - Add line; no-op writes nothing.
- **T8 `void_purchase`:** unused → counters back, `purchase_fix` rows, voided fields; used → 409; reason required.
- **T9 Suppliers:** staff create / edit; owner-only (de)activate; case-insensitive duplicate → 422; `quick_supplier` idempotent; log has no values.
- **T10 Selectors:**
  - Public selector SQL contains no `unit_cost`.
  - available = on_hand − reserved; filters low / out / never.
  - Costed values and totals; `available_for`; `annotate_product_stock`.
  - Query caps.
- **T11 Rules:** edit window boundaries; cost visibility matrix; Europe/Rome "today" around midnight UTC.
- **R1–R5 Races** (`django_db(transaction=True)`, threads + Barrier, PostgreSQL):
  - R1: same `entry_key` in parallel → 1 purchase.
  - R2: parallel edits with the same `loaded_at` → one 409.
  - R3: `receive_purchase` vs `delete_variant` → one wins, no 500, no orphan.
  - R4: receives on {A, B} and {B, A} → no deadlock, both commit.
  - R5: edit vs void → one 409.
- **Portal (A):**
  - V1: role matrix on every route (anonymous 302, customer 403, staff per the matrix, owner 200).
  - V2: purchase POST happy path → 302 + message; 422 keeps lines and shows the error on the line.
  - V3: `1,240` → 422.
  - V4: find fragment ≤ 20 results; a single-variant row adds directly; chips for multi-variant.
  - V5: `_line` shows the last-rate hint to the owner only.
  - V6: staff detail of their own purchase at 23 h shows rates; at 25 h no unique cost string; another staff member's purchase never shows it.
  - V7: stock list and card as staff contain no value / cost.
  - V8: menu items real (`path=`), quick add and bottom bar point to the pages.
  - V9: CSP (no inline script / style / `hx-on`).
  - V10: query caps on all GETs.
  - V11: products table stock column for both roles, no extra queries.
  - V12: numbered pager, per-page pref, scroll-window markup.
  - V13: purchase and supplier stale 409 keeps the typed values.
- **Architecture:** `apps.stock` sits between `portal|storefront` and `apps.catalogue`; `lint-imports` 0 broken.

**Build B:**
- **T12 `adjust_stock`:**
  - Count down and up (delta from `counted`); `expected_on_hand` stale → 409.
  - Add: new adjustment lot with cost.
  - Remove: FIFO spanning; refuses reserved units.
  - Note required; staff refused at service level.
  - Supplier return takes only that supplier's lots and writes a credit + movements.
- **T13 Damaged:**
  - Mark: FIFO → one DamagedLot per origin lot with copied cost; on_hand −, damaged +.
  - Write-off logs `loss`.
  - Repair back into the origin lot, bounded by qty_in.
  - To supplier with a credit; `expected_qty_left` stale → 409.
  - Owner-only.
- **T14 Rates:**
  - Old / new selection (same variant and IVA mode; adjustment and voided lots excluded).
  - BRD example: 10 → 12 = +20 %, margin 60 % → 52 %, suggested €30.00.
  - Exactly 10 % flagged, 9.99 % not; old cost 0; no price; cheaper → no suggestion.
  - `rate_jumps(since)`.
- **T15 `apply_suggested_price`:** owner-only; `expected_price` stale → 409; compare-at conflict → 422; `catalogue.price_changed` logged.
- **T16 Low stock and digest:**
  - Selector rule (active, ever stocked, ≤ threshold, threshold 0 = sold out only).
  - Before 08:00 nothing; after → one Telegram row per active portal user (owner and staff); rerun the same day → no new row.
  - Nothing low → no row; inactive user → none.
  - ≤ 30 lines + "and N more"; owner language.
- **T17 Stock check:** clean → no alert; drift (raw SQL with the trigger deferred and the movement sum broken) → one alert per day; `register_check` used.
- **R6–R8 Races:**
  - R6: two removes of the last unit → one ShortStock.
  - R7: `mark_damaged` vs `receive_purchase` → consistent counters.
  - R8: two write-offs on the same damaged lot → one 409.
- **Portal (B):** role matrix; adjustment / damaged / rate-panel flows; staff 403 on adjustments and on damaged actions; staff damaged list has no €; rate pill and badge owner-only; query caps.

**e2e** `tests/e2e/test_stock_ui.py` (marker `mobile`):

| Test | Checks |
|---|---|
| E1 | Layout at 4 widths on every new page |
| E2 | At 360 px: + → New purchase → find "ros" → single-variant result skips the variant step → qty 3 → rate `10,00` → Add product → multi-variant chip → qty 2 → rate 12.50 → Save → detail total €55.00 → stock list available 3 |
| E3 | Double tap on Save → one purchase |
| E4 | Second purchase pre-selects the last supplier; quick add of a supplier |
| E5 | Staff sign-in: own purchase shows rates; stock pages show no € |
| E6 (B) | Second lot at €12 → stock card panel +20 % and suggested €30.00 → Set price → product shows €30.00 |
| E7 (B) | Count adjustment → mark damaged → write off; numbers update |
| E8 (B) | Staff → 403 on `/portal/adjustments/` |
| E9 (B) | Lighthouse pages render without console errors |

**Commands**
```bash
.venv/Scripts/python.exe manage.py check
.venv/Scripts/python.exe manage.py makemigrations --check --dry-run
ruff check apps tests && ruff format --check apps tests
.venv/Scripts/python.exe -m mypy
.venv/Scripts/lint-imports
.venv/Scripts/python.exe -m pytest apps tests --ignore=tests/e2e -q -p no:cacheprovider
# e2e on a separate port with the e2e DB (see .x/RESUME.md 2026-12-11)
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py migrate
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py runserver 8001 --noreload
E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python.exe -m pytest tests/e2e -m mobile --browser-channel chrome
```

**ui-verifier** (360 / 390 / 768 / 1280 px; no horizontal scroll, taps ≥ 44 px on touch, no console errors; screenshots in `.x/.tmp/`):
- Owner:
  - `/portal/purchases/new/`: add 2 lines (one single-variant, one multi-variant), Save → detail.
  - `/portal/purchases/<id>/edit/`: change qty → saved.
  - Void confirm.
  - `/portal/stock/`: chips Low / Sold out, pager at ≥ 768, scroll window at 360.
  - `/portal/stock/v/<id>/`: lots with costs.
  - `/portal/suppliers/`: new / edit.
  - Products table stock column.
- Staff: the same purchase pages show only their own rates; stock pages show no €; Adjustments is not in the menu and returns 403 by URL.
- Build B: adjustments new (all 4 modes), damaged list + write-off / repair / to supplier, rate panel + Set price.

**Lighthouse mobile gate:** `/portal/purchases/new/` and `/portal/stock/`, Performance ≥ 85 and Accessibility ≥ 90.

## Owner questions (none blocks the build; the default is adopted)
1. Can **staff choose "damaged" when receiving a customer return** (BRD 09 says staff choose; BRD 03 makes adjustments owner-only)? **Default:** yes in plan-012. Receiving a return as damaged does not reduce sellable stock. Marking *existing* stock damaged, write-off, repair and supplier return stay owner-only.
2. ~~Low-stock digest recipients~~ **Decided 2026-12-12: everyone (owner and staff).**
3. **Rate jump**: compare with the previous *purchase* lot of the same variant in the same IVA mode, threshold ≥ 10 %? **Default:** yes. Adjustment lots are ignored.
4. Can **staff see any rate analysis**? **Default:** no. Staff see only their own purchase rates for 24 h (D3).
5. **Q23 IVA**: purchase rates include IVA until the accountant says otherwise? **Default:** yes.
6. **Unit rates with 2 decimals** (invoice line totals divided by the user)? **Default:** 2 decimals, unit rate typed.
7. Digest only for products that have **had stock at least once**, at **08:00**? **Default:** yes.
8. **Return to supplier**: take from that supplier's lots, with the credit prefilled at cost and editable? **Default:** yes.
9. **Repaired items** go back into their original lot (same cost, same age)? **Default:** yes.
10. Purchase date up to **365 days back**, never in the future? **Default:** yes.

## For the independent adversarial reviewer (mandatory; attack these)
1. Find any sequence (edit after partial use, repair, void, count, supplier return, concurrent calls) that makes `qty_left < 0`, `qty_left > qty_in`, `on_hand < reserved`, or counters ≠ Σ lots / damaged lots. Can the deferred trigger be bypassed (`update()` / `bulk_update` / raw SQL / a missing counter update that cancels out)?
2. Lock order with plan-005 (order → stock → providers), catalogue delete (product → stock), `apply_suggested_price` (variant only). Is any deadlock or lost update left? Is "one `lock_stock` call per transaction" enforceable or only a convention?
3. Every path by which staff could see cost: templates, HTMX fragments (`_line`, `_find`), flash and error texts, ActivityLog rendering, history, movement notes, ordering or sorting by value, `format_eur` in a pill, the 24 h boundary (clock skew, timezone, author re-check, owner-created purchases).
4. `entry_key` replay, cross-user reuse, and IntegrityError handling in the savepoint.
5. FIFO: ties, backdated purchases, date edits, voided and zero-cost lots, supplier-filtered returns, spanning with `put_back`.
6. Rate maths: division by zero, IVA mode mixing, compare-at conflicts, rounding, stale `expected_price`, suggestion when the price is null.
7. Append-only and no-delete triggers vs CASCADE from Variant / Product deletes and vs test TRUNCATE.
8. Digest and check jobs: duplicate sends across overlapping ticks, inactive owners, language, missed day, `max_age` vs `every`.
9. Hook registry isolation: can a test or a startup order leave stock hooks unregistered in production?
10. Is skipping re-authentication on owner adjustments acceptable?
11. D0006: confirm that no path here writes Payment, OrderCredit or order status.

## Hand-off to later plans
- **plan-005 (v2.1):**
  - Use `VariantStock` and lock by **variant id**.
  - WP6 builds `StockReservation`, `OrderLineLot` (+ `returned_qty`), the `StockMovement.order_line` column and the `sale_out` kind (by replacing `stk_move_shape`).
  - It builds `reserve / release / consume_fifo` in `apps/stock/services/reservations.py` on `lock_stock` + `take_fifo` (consume lowers `reserved` and `on_hand` together).
  - It registers a reservation check with `stock.checks.register_check` and a delete blocker for variants on open orders.
  - `OrderLineLot.unit_cost` is copied at consumption.
- **plan-003:** stock state on the product page and card via `stock.selectors.stock.available_for`.
- **plan-008:**
  - Dashboard cards: `alerts.low_stock_count()`, `rates.rate_jumps(since=today − 30)`.
  - The activity log page renders `stock.*` rows for owners only.
  - Counter sale consumes through plan-005's `consume_fifo`.
- **plan-012:**
  - Kinds `return_in` (`put_back` into the `OrderLineLot` lots) and `return_damaged` (on_hand 0, damaged +q).
  - `DamagedLot.return_line` FK and `source=return`.
  - Staff damaged-on-receipt per owner question 1.
- **plan-014:** R6 (sold-profit split from `OrderLineLot` + `rates.rate_change`), R7 (stock selectors + `stock_values`), R8 (purchases), R11 (`StockMovement` by `batch`).
- **Suggestions** (to `.x/.ai-suggest-me/`, not in this plan):
  - Move the scroll window and numbered pager into shared portal modules.
  - Owner Telegram when a staff purchase has a rate jump.
  - Keep a purchase draft in `sessionStorage` while offline.
  - Barcode / SKU scan with the phone camera.


---

## Review amendments v2 (2026-12-12; independent adversarial review). These OVERRIDE anything above that contradicts them.

Status of the plan: **v2, owner approved ("approved", 2026-12-12), owner decisions: low-stock digest goes to every active portal user (owner and staff); all other defaults accepted.** The review found 0 Critical, 6 High, 9 Medium, 9 Low. All are folded in below.

### High
**H1 `lock_stock` (replaces the earlier algorithm).**
```
def lock_stock(variant_ids) -> dict[int, VariantStock]   # inside atomic; empty set refused
  1. ids = sorted(set(ids))
  2. INSERT INTO stock_variantstock (variant_id,on_hand,reserved,damaged,updated_at)
     SELECT v.id,0,0,0,now() FROM catalogue_variant v WHERE v.id = ANY(%s) ORDER BY v.id
     ON CONFLICT (variant_id) DO NOTHING            -- missing rows first, in id order
  3. VariantStock.objects.select_for_update(of=("self",)).filter(variant_id__in=ids).order_by("variant_id")
  4. SELECT id FROM catalogue_variant WHERE id = ANY(%s) ORDER BY id FOR KEY SHARE
     -- new statement: waits for an in-flight delete and then sees it; takes the KEY SHARE locks the
     -- deferred FK checks need, in id order, before anything is written
  5. an id missing in 3 or 4 -> ValidationFailed({"variant": [...]}) (the savepoint drops step 2's row)
  Guard (always on): ids held are recorded on connection.atomic_blocks[0]; a later call in the same outermost
  block asking for an id not held and lower than the highest held id raises LockOrderError (re-locking held ids is allowed).
```
Rules: no transaction locks a Variant row FOR UPDATE and then takes stock locks. WP1 changes `set_variant_price` (catalogue/services/prices.py) and `apply_price_change` (bulk.py) to `select_for_update(no_key=True)`. `variants_in_use` calls `lock_stock(ids)` itself. R3 asserts 422 and that no row exists for the deleted variant. New race R9: bulk price change {A,B} ∥ receive with lines [B,A] → both commit. (Django creates PostgreSQL FKs DEFERRABLE INITIALLY DEFERRED, so FK checks and their FOR KEY SHARE locks happen at COMMIT.)

**H2 `take_fifo` and `reserved`.**
```
def take_fifo(stock, qty, *, supplier_id=None, from_reserved: int = 0) -> list[Taken]
  # pre: 0 <= from_reserved <= min(qty, stock.reserved); qty - from_reserved <= on_hand - reserved
  #      else ShortStockError before any write.
  # counters change in ONE statement: UPDATE stock_variantstock SET on_hand=on_hand-%s, reserved=reserved-%s,
  #      updated_at=now() WHERE variant_id=%s; then stock.refresh_from_db().
  # adjustments / damaged pass 0; plan-005 consume passes from_reserved=qty.
```
Counters are written only by `take_fifo` / `put_back` / helpers with F() updates on the instance from `lock_stock`, never by `save()` of a separately fetched VariantStock. T5 adds: on_hand 2, reserved 2 → `take_fifo(2, from_reserved=2)` ok; `take_fifo(1)` → ShortStockError.

**H3 void / remove line and reserved units.** Remove a line / void only when the lot(s) are unused **and, after `lock_stock`, available ≥ Σ qty_left of the removed lots per variant**; else 409 ShortStockError ("N are reserved by open orders"). T8 adds: reserved = on_hand (set directly) → void → 409, nothing changed.

**H4 `update_purchase`.** Order: lock Purchase → re-read actor and window → `lock_stock(old ∪ new variant ids)` → `PurchaseLine.objects.select_for_update(of=("self",)).filter(purchase_id=…, voided_at__isnull=True)` and their lots → only then compute "used" (`qty_in − qty_left`) and available. Posted `line_id`s must equal exactly that set. A missing id → 422 "form incomplete". An id that is unknown, voided or of another purchase → 422, nothing written. A variant different from the line's variant → 422. T7 adds: a foreign line_id → 422 and the other purchase is unchanged.

**H4b global lock order since plan-020 (supplier payments).** Supplier row (`select_for_update(no_key=True, of=("self",))`: `no_key` always, because `update_purchase`'s deferred FK check takes FOR KEY SHARE on the supplier) → SupplierPayment header (`void_supplier_payment`, `no_key`) → Purchase row(s), id ascending, in ONE query → VariantStock rows (`lock_stock`) → lines / lots → PurchasePayment rows. Supplier credit is consumed only under the Supplier lock (`receive_purchase`, `pay_supplier`); it only grows (void, trim, conversion) without it. Every Supplier lock is `no_key`, including `update_supplier` and `set_supplier_active`. Code: `lock_supplier` lives in `apps/stock/services/credit.py`; `apps/stock/services/supplier_payments.py` has `locked_credit_parts`.

**H5 locking with joins.** Every `select_for_update` in apps/stock uses `of=("self",)` and never `select_related`. The supplier filter is a WHERE on `purchase_line__purchase__supplier_id` (inner join). R9b: supplier return on A ∥ `update_purchase(P)` → no deadlock.

**H6 S2 by construction.** Public selectors return `.values(...)` rows or frozen dataclasses built from them. They never return StockLot, PurchaseLine, DamagedLot, SupplierCredit, StockMovement or Purchase instances. Staff movement rows carry no `note`; owner notes come from `movements_with_notes()`. T10 adds: every staff page and fragment is rendered with `string_if_invalid='INVALID%s'` and must contain neither "INVALID" nor the unique cost string.

### Medium
- **M1 triggers (add to migration 0002):** (4) BEFORE UPDATE triggers refuse changes to `variant_id`, `source`, `purchase_line_id`, `created_at` on stock_stocklot and to `variant_id`, `lot_id`, `source`, `unit_cost`, `cost_includes_vat` on stock_damagedlot. (5) The constraint trigger also fires AFTER DELETE on stock_variantstock (checks `OLD.variant_id`); `stock_check_variant(v)` re-reads `on_hand`, `damaged` and both SUMs and never uses `NEW.*` values. (6) BEFORE DELETE raises on stock_purchase, stock_purchaseline, stock_suppliercredit.
- **M2 stock check (F13):** each check is ONE SQL statement (CTEs), one snapshot. (a) per variant: counters vs Σ lots, Σ damaged lots, Σ movement deltas (missing row = 0); (b) per lot: `qty_left = Σ on_hand_delta WHERE lot_id = L`, per damaged lot likewise; (c) purchase lots: `qty_in = line.qty`, `unit_cost = line.unit_cost`, `received_on = purchase.date`, `cost_includes_vat = purchase.rates_include_vat`, voided line ⇔ voided lot. Task `stock_check`: `every=1 h`, `max_age=3 h`, `timeout=2 min`; alert dedupe `stock-check:<Rome date>:<owner_id>`. The `checks` registry gets `registered_checks()` / `restore_checks()` for tests.
- **M3 digest scheduling (contradiction fixed):** recipients are **every active owner and staff user**; drift alerts go to active owners only. `low_stock_digest`: `every=5 min`, `max_age=30 min`, `timeout=2 min`; return early while `localtime().hour < STOCK_DIGEST_HOUR`; otherwise compute `low_stock()` once and queue one Telegram message per active portal user without the key `low-stock:<localdate>:<user_id>`. Rule: the first run at or after 08:00 in which something is low; at most one digest per user per day; never backfills a missed day. Context `{date, rows:[{name_it,name_en,label_it,label_en,sku,available,threshold}], more}`; templates use `name_en|default:name_it` for EN; language is the recipient's.
- **M4 staff cost routes:** views drop owner-only `show` / `sort` values for staff before calling the selector (V7: `?sort=-value&show=rate_up` gives staff the default rows and order). `purchase_list(q)` matches supplier name, invoice_ref, product name and SKU only. Totals come from `purchases.totals_with_cost(ids)`, called only with ids where `can_see_purchase_costs` is true. The supplier form's last 5 purchases show date, lines and pcs, plus a total only for rows the viewer may see. Staff, window closed: GET edit/void → 403 "The 24-hour edit window has closed"; POST → 409 that echoes only the typed values, never DB costs.
- **M5 `apply_suggested_price`:** one transaction: `Variant.objects.select_for_update(no_key=True).get(pk)` → owner re-check → `expected_price` compared under the lock (409) → `set_variant_price(locked, price, locked.compare_at_price)`.
- **M6 edit form:** each line posts hidden `line_id[]` ('' when new), `variant[]`, `qty[]`, `unit_cost[]` and `remove[]` ('0'/'1', toggled by JS, never a checkbox). The "date up to 365 days back" rule applies on edit only when the date changes. An edit with no active lines left → 422 "Use Void".
- **M7 stock state:** register the products column with `phone=True`. One pure rule `rules.stock_state(available, threshold, ever_stocked) -> never|out|low|ok` (ever_stocked = has a non-voided lot; precedence never > out > low). Product: available = Σ over active variants (all variants if none is active); Low = any active, ever-stocked variant is low. Used by stock chips, the products column, `low_stock()` and `low_stock_count()`; lives in Build A.
- **M8 e2e repeatability:** each test creates its own `ZZE2E<ms>` products (single-variant and with options), asserts deltas, and cleans up by deactivating the product (products with lots cannot be deleted, I8). Demo products are never purchased.
- **M9 test infra:** drop the custom teardown fixture (Django already runs `SET CONSTRAINTS ALL IMMEDIATE` at teardown); drift tests run inside `with transaction.atomic():` and roll back that savepoint; race tests use a `shop_settings` fixture (`get_or_create(pk=1)`); WP3 uses a new `apps/portal/tests/stock_fixtures.py` (no hook clearing); `apps/stock/tests/conftest.py` gets an autouse guard asserting both stock hooks are registered.

### Low (patch during the build)
- **L1** `is_rate_jump = new > 0 and (old == 0 or new >= old*(1+Decimal(pct)/100))`; T14 adds 0→0 = no jump, 0→5 = jump shown as "—".
- **L2** the purchase form posts the `rates_include_vat` value shown in the chip; a mismatch → 409 "IVA setting changed".
- **L3** `quick_supplier` with an inactive same-name supplier → 422 "A deactivated supplier has this name"; a lost UNIQUE race is caught in a savepoint, re-read, and the existing supplier returned.
- **L4** adjustment lots: `received_on = localdate()`, `cost_includes_vat` = current setting; `StockLot.unit_cost` CHECK `< 100000`; "latest" lot = `(received_on, id)`; `rate_jumps(since)` filters on the new lot's `received_on`; margin and change % rounded to 0.1 half-up; sorting by `-value` annotates the value in the main query.
- **L5** mypy: extend `pyproject.toml` to `apps/*/selectors/*.py` and `apps/stock/{rules,checks,tasks}.py` (pyproject.toml belongs to WP1).
- **L6** UI: all non-submit buttons (−, +, ✕, + Add product, chips) get `type="button"`; icon-only buttons get `aria-label`; the find sheet has `role="dialog" aria-modal="true"`; Enter in qty → rate, Enter in rate → sheet; use `data-pfind-*` attributes (catalogue.js already binds `[data-find-open]`); stock rows need a dedupe key for the scroll window; add `suppliers.per_page` now (adjustments and damaged in B).
- **L7** move `checks.py` (`register_check` / `run_checks`) to WP1; Build B must be live before plan-005 goes live; plan-004 owns `describe_stock_activity()` for plan-008.
- **L8** docs: BRD 03 §5 puts the rate table on the product page → link the stock card from the product page; BRD 05 R8 needs a lock on rates and totals (D3) in the plan-014 hand-off; process-flows §9 "booked as loss" → "at risk until write-off (D5)"; F14: the `new-purchase` URL does change from its placeholder to the real path. New owner question 11 (default yes): does a staff author see owner-added lines during their 24 h window?
- **L9** note for plan-005/012: a migration must not write stock rows and ALTER stock tables in the same transaction (PostgreSQL refuses ALTER TABLE with pending trigger events).
