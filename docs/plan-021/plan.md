# Plan 021 — Purchase returns (goods back to the supplier, as supplier credit)
Status: **built 2026-12-22 (home PC), reviewed and verified; committed (not pushed)** (see "Build notes" at the end) · adversarial review done 2026-12-21 (fixes below); all owner answers given 2026-12-21 (defaults approved) · Created: 2026-12-21 · Depends on: **plan-020** (supplier credit, ledger)

> Owner (2026-12-21, paraphrased): "A return is a transaction like a purchase. When I load items, I see them purchase by
> purchase with their rate, so I know which product was bought at which rate. The return becomes credit with the supplier,
> and the next purchase gets that money as payment by itself. The supplier may pay cash back, or may not. Damaged stock
> is our own loss: it is never returned to the supplier."

## Goal and acceptance criteria
1. **New transaction "Purchase return"** (Stock → Returns): supplier (required), date, supplier's credit-note no. (optional), note, lines. Number `RET-2026-000001` (its own sequence, never reset, like purchases).
2. **Purchase-wise lines:**
   - After the supplier is chosen, **Add product** opens the sheet (plan-004 design). It lists that supplier's purchased products that still have units in stock. Under each product are its purchase lots: purchase no. · date · rate (incl./excl. IVA) · bought · still in stock (free units).
   - Picking a lot adds a line: product · from ACQ-… · rate (read-only, the lot's purchase rate) · qty (stepper, max = free units of that lot) · line total.
   - The same product from two purchases gives two lines.
3. **Credit total:**
   - It defaults to Σ qty × rate. It may be typed, like the purchase bill total (the supplier's credit note may differ).
   - It is **required** when a line comes from a purchase whose rates exclude IVA.
4. **Saving** (one transaction):
   - stock leaves the chosen lots (`qty_left` and `on_hand` go down; movement `supplier_return` linked to the return line);
   - the credit total becomes **supplier credit** (plan-020): a `SupplierPayment` header with `origin="return"`, no payment type, amount = credit total, linked to the return;
   - the next purchase of that supplier uses it by itself on save (plan-020 AC10), and Pay supplier shows it.
5. **Cash refund (optional):**
   - On the supplier page, **Record refund** (date, type, reference, amount ≤ the supplier's credit) records cash the supplier paid back.
   - It uses credit oldest first through `RefundUse` rows (refund → header, amount), so every header keeps amount ≥ allocations + refund uses.
   - A refund is voided as a whole (owner); its credit comes back.
6. **No edit; void only.**
   - A return is never edited: a mistake is voided and entered again.
   - Void (owner, reason required) puts the units back into their lots (`put_back`), voids the credit header and its allocations (those purchases become due again: the void page lists them with amounts), and is refused while a live refund uses that credit ("void the refund first").
7. **Ledger (plan-020 B) gains two row kinds:**
   - **Purchase return (−)** on its date, from the return (the credit header of origin "return" is not listed again);
   - **Refund received (+)** on its date.
   - The balance identity (final balance = due − credit) still holds; a test covers it.
8. **Cash reports:**
   - Returns are not cash. Return headers never count as cash out.
   - Refunds are cash in on their date.
9. **Old paths removed** (owner: damaged stock is our own loss; returns go through this screen):
   - **Damaged → "Send to supplier"** is removed (view, form option, template, service `damaged_to_supplier`).
   - **Adjustments → reason "Return to supplier"** is removed (it took FIFO units with a `SupplierCredit` note). Old rows stay readable in the history.
10. **Locks and money rules:**
    - The plan-020 global order is used: Supplier (`no_key`) → Purchase(s) id asc → stock (`lock_stock`) → lots → payment rows.
    - A return locks the Supplier, the purchases of the chosen lots (to stop a concurrent purchase edit or void from moving the lot), then stock.
    - Free units are checked under the stock lock (H3: on_hand − reserved).
11. **Purchases with returned units:** the lot counts as used, so `void_purchase` is refused and the returned lines are locked in the purchase edit, as today. The purchase page shows "Returned: n pcs (RET-…)".
12. **D3:** returns, refunds and the lot picker show purchase rates, so they are **owner only** (Q1).
13. Activity log: `stock.return_created`, `stock.return_voided`, `stock.refund_added`, `stock.refund_voided`. History on the return page.

## Open questions for the owner (defaults in **bold**)
- **Q1. Who may make a return?** **Owner only** (the picker shows every purchase rate).
- **Q2. Old `SupplierCredit` notes** (made by Adjustments/Damaged "to supplier" before this plan): **kept as read-only notes on the supplier page, not counted as credit.** If one is real money still owed, the owner enters it once as a Pay-supplier-style "opening credit". (Alternative: a one-time conversion of every old note into credit.)
- **Q3. Credit total for excl.-IVA purchases:** **typed by the user** (from the supplier's credit note). Suggestion shown: lines × (1 + the shop's IVA rate).
- **Q4. Refund above the credit:** **refused.**

## Approach
- **Data** (migration `stock/0009_purchase_return`, after plan-020's 0008):
  - `PurchaseReturn`: number (sequence + trigger, like `Purchase`), supplier FK PROTECT, date, credit_ref (60), note (500), credit_total Decimal(12,2), entry_key unique, created_by / created_at, voided_at / voided_by / void_reason (pair and reason CHECKs).
  - `PurchaseReturnLine`: return FK, lot FK (`StockLot`, source = purchase), variant FK, qty (1..MAX_QTY), unit_cost (copied from the lot), position. CHECK qty > 0. UNIQUE(return, lot).
  - `SupplierPayment` (plan-020): `origin` gains `"return"`. A nullable `purchase_return` FK, unique where set. `method` is nullable only when origin = return (CHECK).
  - `SupplierRefund`: supplier, paid_on, method, reference, amount, entry_key, created_by / created_at, void columns, append-only trigger.
  - `RefundUse`: refund FK, header FK, amount, void columns.
  - The plan-020 deferred trigger becomes: live allocations + live refund uses ≤ header amount.
  - `StockMovement.purchase_return_line` FK null (shape rule: `supplier_return` with `lot` + `purchase_return_line`).
- **Services:**
  - `apps/stock/services/returns.py`: `receive_return(...)` and `void_return(...)`. It reuses `lock_stock`, `check_available` and `record`, takes units from the chosen lot (not FIFO), and creates the credit header.
  - `apps/stock/services/refunds.py`: `add_refund`, `void_refund`.
- **Selectors:**
  - `returns.py`: list, detail, and the lot picker `returnable_lots_with_cost(supplier_id, q)` (live purchase lots of the supplier with qty_left > 0, free units, rate, purchase no. and date).
  - `supplier_ledger.py` gains the two row kinds.
- **Rejected:** a return as a negative purchase (it breaks the purchase number, the pay state and the lot rules). A return without a lot (FIFO), as the old Adjustments path did: the owner wants to see and choose the purchase rate.

## Work packages (non-overlapping files)
1. Models + migration 0009 (+ triggers, sequence).
2. Services `returns.py`, `refunds.py`, and the plan-020 trigger update. Remove `damaged_to_supplier` and the adjustment `supplier` mode (services, forms, views, templates, tests).
3. Selectors `returns.py`, the ledger rows.
4. Portal:
   - `views_returns.py` (list, new, find/lot fragment, detail, void), refund views on the supplier page;
   - `forms_returns.py`, `urls.py`, `texts.py`, activity labels;
   - the menu entry Stock → Returns.
5. Templates:
   - `templates/portal/returns/{list,form,detail,void,_line,_lots}.html`;
   - `suppliers/refund.html`, `suppliers/refund_void.html`;
   - the purchase detail gets the "Returned" note;
   - the damaged and adjustments templates lose the supplier options.
6. JS: the return form reuses the purchase form behaviour (`stock.js`: sheet, steppers, totals) with `data-return`. The lot picker is an htmx fragment.
7. Tests:
   - `apps/stock/tests/test_returns.py`, `test_refunds.py`: stock math, lot limits, reserved units, credit header, void (with and without used credit, refused with a refund), races with receive and edit, the ledger identity, cash-report exclusion;
   - portal page tests;
   - e2e `tests/e2e/test_returns_ui.py`.

## UI (phone first, 360 px)
- **Return form:**
  - header "New return" + Total credit, Save;
  - Details card: Supplier (combo), Date (date picker), Credit note no., Note;
  - Products card: Add product (sheet).
- **Sheet:** search box; under each product, its lots as tappable rows "ACQ-2026-000041 · 01/12/2026 · €4.20 · 6 in stock".
- **Line:** name · "from ACQ-… at €4.20" · stepper (max = free units) · line total.
- **Credit card:** Credit total (default = sum; required for excl.-IVA lots), and a note "This becomes credit with <supplier>".
- **768 px and up:** the same two-column layout as the purchase form. The lot rows in the sheet become a small table.
- **List:** RET no. · date · supplier · pcs · credit (owner) · Voided pill.
- **Supplier page** (owner): Credit €x (now including returns), Record refund, the returns in the history.

## Risks
- **The same lot returned twice at once:** the stock lock + `qty_left` re-check under the lock.
- **A purchase edit or void racing a return on the same lot:** the purchase lock is taken first, in the global order.
- **Credit already used when a return is voided:** the purchases become due again. The void page lists them. Refunds block the void.
- **Removing the old supplier paths:** old movements and `SupplierCredit` rows stay valid (append-only); only the entry points go.

## Verification
- Unit (xdist), ruff, format, mypy, lint-imports, `makemigrations --check`.
- e2e at 360/390/768/1280: pick a supplier → Add product shows lots with rates → return 2 pcs → stock −2, credit +€x → a new purchase of that supplier uses the credit → void the return → stock back, credit gone.
- Independent adversarial review of this plan before building, and of the code after.

## Review 1 — fixes adopted 2026-12-21 (they override the sections above where they differ)
1. **Payment type of return credit:**
   - New `SupplierPayMethod.RETURN_CREDIT = "return_credit"`, never offered in forms.
   - Headers with origin=return and their allocations use it, so `method` stays NOT NULL. A CHECK allows it only when origin=return.
   - The purchase page shows such an allocation as "From return RET-…".
   - Cash-out reports leave out origin=return headers.
2. **Movement shapes** (`stk_move_shape`):
   - `supplier_return` = (the old shape with `supplier_credit` set) OR (`purchase_return_line` set AND lot set AND on_hand_delta < 0 AND damaged_delta = 0 AND `supplier_credit` NULL).
   - A new kind `return_void`: on_hand_delta > 0, damaged_delta = 0, lot and `purchase_return_line` set. `void_return` writes it after `put_back`, so `check_lot_movements` and `check_variant_counters` still reconcile.
   - Labels in `texts.py`.
3. **Supplier stays fixed:**
   - After locking the purchases, `receive_return` re-checks that each purchase is live, its supplier = the return's supplier, and the lot is not voided.
   - `update_purchase` refuses a supplier change while any lot of the purchase has a live return line.
4. **`void_return` lock order:**
   1. Supplier (`no_key`);
   2. the return row;
   3. the purchase ids of its lots ∪ those of its header's live allocations, locked in one query, id ascending;
   4. `lock_stock`;
   5. the lots;
   6. the live allocations, re-selected FOR UPDATE and voided;
   7. one `return_void` movement per line;
   8. pay states refreshed.
   - `add_refund` takes the Supplier `no_key` lock before it reads credit.
5. **Adjustments history:** `selectors/adjustments.py` `_ADJUSTMENT` is filtered to `supplier_credit__isnull=False`, so the new return movements never show as adjustments.
6. **A voided return must not block a purchase void forever:** `lock_state` ignores `supplier_return` and `return_void` movements whose return is voided. Test.
7. **AC11, exactly:** returned units count as used. Like other used units, the purchase edit keeps a used line (no removal, no date change) and allows its qty to go down only to the used qty. A rate change on that line does not touch the return, which keeps the rate it copied.
8. **Line limit:**
   - max per line = min(lot `qty_left`, variant free units − the other lines of the same variant in this return);
   - the server runs `check_available` on the per-variant sums (reservations are per variant, not per lot).
9. **Credit invariants (extend plan-020):**
   - an origin=return header is live exactly when its return is live, and its amount = `credit_total`, which must be > 0;
   - the ledger lists origin=return headers only as the Return row, never as a Payment row;
   - the plan-020 ledger identity (final balance = due − credit) was checked with returns and refunds, and holds.
10. **Refunds, simpler (the `RefundUse` table is dropped):**
    - one per-supplier rule: Σ live refunds ≤ Σ over live headers of (amount − live allocations);
    - every action that lowers credit (placing credit on a purchase, add_refund, void_return, void_supplier_payment) checks it under the Supplier lock, and a deferred trigger checks it as a backstop;
    - credit placed on a purchase = min(payable, available), where available = that sum − live refunds;
    - voiding a return or a payment header is refused only when the credit would fall below 0 ("void the refund first").
11. **Old paths:**
    - removed: the `supplier` adjustment mode (`MODES`, the form, the `supplier_id` / `credit_amount` parameters of `adjust_stock`) and `damaged_to_supplier`;
    - kept, so old rows still read: the activity label `stock.damaged_to_supplier` and the "Returned to supplier" text;
    - tests cleaned up: `test_services_adjustments`, `test_services_damaged`, `test_races_adjust`, `test_races_purchases`, `test_adjustment_pages`, `test_damaged_pages`. History tests build their old rows with the ORM.
12. **Numbering and replay:**
    - its own sequence `stock_purchasereturn_number_seq`, with the fixed-number trigger copied from migration 0006; gaps after a rollback are accepted;
    - an `entry_key` replay follows `_replay`: the same user gets the first return, anyone else gets 409;
    - `SupplierRefund` is replayed the same way.

- **Q5. Typed credit total above Σ qty × rate:** **allowed, with a warning above 1.25×.**
- **Q6. Staff see "Returned: n pcs" on their purchase page:** **yes, quantities only.** The RET link and amounts stay owner-only.
- **Owner, already decided (2026-12-21):** return credit waits for the **next purchase** of that supplier. The supplier may show "Due €x" and "Credit €y" at the same time; the owner can settle the due with Pay supplier using the credit (see plan-020 Q).

## Build map (2026-12-22, architect, against the code at 4e4d40d) — overrides the sections above where they differ
Written after plan-020 was built. Read with `docs/plan-020/plan.md` "Build notes".

### 0. Settled before the build
1. **"Settle the due with Pay supplier using the credit" does not exist in plan-020**: `pay_supplier` places only the money of the header it creates; existing credit is used only by `place_credit` when a new purchase is received. plan-021 is built without it (return credit waits for the next purchase, as the owner also said). A small follow-up `apply_credit(supplier_id, allocations)` is proposed in `.x/.ai-suggest-me/2026-12-22-apply-credit-to-due.md` (owner decision).
2. **URL / menu clash:** `/portal/returns/` and menu key `returns` are Sales → Returns (plan-012, customer returns). Purchase returns use menu key `purchase-returns`, label "Purchase returns", path `/portal/purchase-returns/`, URL names `purchase_return_*`, templates `templates/portal/purchase_returns/`.
3. **Q3 suggestion:** `ShopSettings` has no IVA rate, so no "lines × (1 + IVA)" suggestion: the credit total is required for excl.-IVA lines, with a hint.
4. Migration number is **0011** (not 0009). `RefundUse` is dropped (Review 1 #10). `method` stays NOT NULL (Review 1 #1).

### 1. Credit with refunds (plugs into plan-020)
- **Available (net) credit** = Σ live headers (amount − live allocations) − Σ live refunds.
  - `selectors/supplier_payments.supplier_credit_with_cost(sid, *, excluding_header=None)` returns the net value in one statement (supplier page pill, Pay page pill, purchase form `_credit_for`). `credit_parts_with_cost` stays per-header gross (draw order). New `live_refunds_with_cost(sid)`. History `credit_now` per header stays gross; refunds are their own entries.
  - `credit.place_credit`: `left = min(due, net credit)`, then oldest header first as today. `supplier_payments.locked_credit` returns net.
  - Pay supplier's "€z goes to credit" line is unchanged (only the new header's unplaced part).
- **`void_supplier_payment` also refuses:** an `origin=return` header (LockedError "This credit comes from a return: void the return."), and any header when `supplier_credit_with_cost(sid, excluding_header=h) < 0` (LockedError "Void the refund first.").
- **Deferred triggers:** keep the per-header check of 0008; add per-supplier `stock_check_supplier_credit(sid)` (live refunds ≤ Σ live headers − their live allocations), early return when the supplier has no live refund (partial index); called at the end of a replaced `stock_check_supplier_payment()` and by a constraint trigger on refunds.
- `release_excess` / `void_purchase_payments`: no change (they only raise credit). A trim of a return-credit allocation re-inserts with the header's `return_credit`, RET number and date, so the 0010 guard passes.
- **Enums / CHECKs (models.py):** `SupplierPayMethod.RETURN_CREDIT = "return_credit"`, `SupplierPayOrigin.RETURN = "return"`; constants `CASH_PAY_METHODS` (the 5 cash values) + `CASH_PAY_CHOICES`.
  - `stk_spay_method`: (method in cash AND origin ≠ return) OR (method = return_credit AND origin = return).
  - `stk_spay_origin`: payment → both links null; overpaid → source_purchase set, purchase_return null; return → purchase_return set, source_purchase null.
  - `stk_ppay_method`: method in cash OR (return_credit AND supplier_payment not null).
  - `pay_state.check_method` checks `CASH_PAY_METHODS`; `PaymentForm` and `SupplierPayForm` use `CASH_PAY_CHOICES` (return credit is never offered; a crafted POST gets 422).
- Return header: `paid_on` = return date, `method` = return_credit, `reference` = `ret.number` (available after `create()`: `db_returning` for `db_default`). `MAX_PAYMENTS` unchanged.
- **Supplier change:** `purchase_edit._plan_header` refuses when the purchase has a supplier and any live return line on its lots; 0011 replaces the body of the 0009 function `stock_purchase_alloc_guard` (same trigger) with this EXISTS check too.
- **Lock state:** `lock_state` and `selectors/purchases.used_line_ids` exclude `supplier_return` / `return_void` movements whose return is voided (Review 1 #6). AC11 already holds (`used = qty_in − qty_left` includes returned units).
- **AC8:** no cash report exists yet (plan-014); document that `origin=return` headers are never cash out and refunds are cash in.

### 2. Data: `stock/0011_purchase_return` (additive)
1. RunSQL: sequence `stock_purchasereturn_number_seq`, `stock_purchasereturn_format_number(n, at)` → `'RET-' || YYYY (Europe/Rome) || '-' || pad6`, `stock_purchasereturn_next_number()` (copied from 0006; reverse drops them).
2. `PurchaseReturn`: number (20, unique, `db_default`), supplier FK PROTECT `purchase_returns`, date, credit_ref (60), note (500), credit_total Dec(12,2) CHECK 0 < x < MAX, entry_key unique, created_by/at, voided_at/by/void_reason (pair + reason CHECKs); indexes (supplier, −date), (−date, −id).
3. `PurchaseReturnLine`: purchase_return FK `lines`, lot FK StockLot PROTECT `return_lines`, variant FK, qty CHECK 1..MAX_QTY, unit_cost Dec(10,2) + cost_includes_vat (copied from the lot), position; UNIQUE(purchase_return, lot).
4. `SupplierRefund`: supplier FK `refunds`, paid_on, method (16, cash CHECK), amount (12,2, > 0), reference (80), entry_key unique, author + void columns; indexes (supplier, paid_on) and (supplier) WHERE voided_at IS NULL.
5. `SupplierPayment.purchase_return`: OneToOne, null, PROTECT, related `credit_header`.
6. `StockMovement.purchase_return_line`: FK null, PROTECT.
7. `MovementKind.RETURN_VOID = "return_void"`; AlterField choices of kind and method/origin.
8. Replace CHECKs `stk_spay_method`, `stk_spay_origin`, `stk_ppay_method`, `stk_move_shape`: `supplier_return` = old shape OR (line + lot set, on_hand < 0, damaged = 0, supplier_credit null); `return_void` = (on_hand > 0, damaged = 0, lot + line set); every other kind needs line null.
9. RunSQL: void-only + no-delete triggers on return and refund; generic `stock_append_only()` (TG_TABLE_NAME) on return lines (UPDATE, DELETE); BEFORE INSERT `stock_purchasereturnline_guard` (lot source purchase, same variant, lot's purchase live and of the return's supplier, return live, cost and VAT flag equal the lot's); deferred `stock_check_purchase_return(rid)` (exactly one header origin return, method return_credit, amount = credit_total, same supplier, paid_on = date, reference = number, live ⇔ live; ≥ 1 line), fired by a constraint trigger on the return and from a replaced `stock_supplierpayment_invariant()` when `purchase_return_id` is set; `stock_check_supplier_credit(sid)`; the replaced `stock_purchase_alloc_guard()`. Reverse restores the 0008/0009 bodies.
10. Last: `RunPython(noop, _refuse_if_money)` — reverse refuses while any return or refund row exists.
- `checks.py`: `check_return_credit` (one statement: header consistency and refunds ≤ free credit), registered.

### 3. Services (R1)
- `fifo.take_from_lot(stock, lot, qty)` (caller holds the stock + lot locks; F() updates, refresh). `movements.record` gains `purchase_return_line_id`.
- `services/returns.py`: `ReturnLineInput(lot_id, qty, rate_seen)`; `receive_return(*, actor, entry_key, supplier_id, date, credit_ref="", note="", lines, credit_total=None) -> (PurchaseReturn, created)`.
  - Before locks: `require_owner`; `_replay` (same user + same supplier → first return, else DuplicateEntryError); `check_date`; `clean_text` → credit_ref; 1..`STOCK_PURCHASE_MAX_LINES` lines, no lot twice (`lines.i.lot`), `check_qty`, `check_unit_cost(rate_seen)`; credit_total via `check_payment_amount`.
  - In the transaction: `lock_supplier` → `fresh_actor(owner_only)` → `_replay` again; lot → purchase ids (no lock); lock purchases (one query, id asc; each live and of this supplier, else `ValidationFailed{"lines": "Choose stock of this supplier."}`); `lock_stock(variants)`; lock lots FOR UPDATE ordered (variant, received_on, id) and re-check (lot not voided; `qty_left ≥ qty` else `lines.i.qty`; `unit_cost == rate_seen` else StaleEditError; date ≥ every purchase date); `check_available(stocks, per-variant sums)`; total (excl.-IVA lot without a typed total → `ValidationFailed{"credit_total"}`; else typed or Σ qty × cost, > 0); savepoint header insert (lost race → replay); per line insert, `take_from_lot`, `record(SUPPLIER_RETURN, −qty)`; credit header (`entry_key = uuid5(key, "credit")`, origin return, method return_credit, `reference = ret.number`); log `stock.return_created` (`object_type="stock.purchase_return"`; ids, qty, cost, totals; never credit_ref / note). No credit is placed.
- `void_return(return_id, *, actor, reason) -> VoidReturnResult(ret, voided, reopened)`: lock order Supplier → return row → header (NO KEY UPDATE) → purchases (lots ∪ allocations, one query, id asc) → `lock_stock` → lots → allocations re-selected FOR UPDATE. Refused ("Void the refund first.") when `supplier_credit_with_cost(sid, excluding_header=h) < 0`. Per line `put_back` + `RETURN_VOID +qty`; void allocations (neutral reason "Return voided"), header, return; `refresh_pay_states`; log `stock.return_voided`; a second void → `voided=False`.
- `services/refunds.py`: `add_refund(supplier_id, *, actor, entry_key, paid_on, method, amount, reference="") -> (SupplierRefund, created)` (owner only; cash `check_method`; `lock_supplier`, `fresh_actor`, replay; amount > net credit → `ValidationFailed{"amount": "This is more than the supplier's credit."}`; log `stock.refund_added`, `object_type="stock.supplier"`). `void_refund(refund_id, *, actor, reason)` (Supplier lock → refund NO KEY lock; always allowed; log `stock.refund_voided`).

### 4. Selectors
- R3 `selectors/returns.py`: `returnable_lots_with_cost(supplier_id, q="", limit=60)` (one query: source purchase, lot live, qty_left > 0, purchase live and of the supplier; q on name / SKU / ACQ; `variant_free` = on_hand − reserved floor 0; `free = min(qty_left, variant_free)`; purchase id / number / date, unit_cost, cost_includes_vat); `return_lot_with_cost(lot_id, supplier_id)`; `return_suppliers()`; `return_list_with_cost(q, supplier_id, voided)` (pcs, line count, one query); `return_detail_with_cost(id)` (header, lines with ACQ, header's live allocations + credit_now); `return_history(id)`; `returned_qty_by_line(purchase_id)` (live only, no money); `purchase_returns_with_cost(purchase_id)`; `legacy_credit_notes_with_cost(supplier_id)` (old `SupplierCredit`, read-only, Q2).
- R3 `supplier_ledger.py`: header branch `AND sp.origin <> 'return'`; new branches return (src 3, minus, number = RET, invoice_ref = credit_ref) and refund (src 4, plus); effect sign by src; window totals `tot_returns`, `tot_refunds`; `Ledger.total_returns`, `total_refunds`, properties `total_debit`, `total_credit`; closing = opening + purchases − paid − returns + refunds; `LedgerRow.kind` ∈ purchase / payment / return / refund (debit for purchase and refund); `hid` column so return rows expand "purchases paid / credit now".
- R1 `supplier_payments.py`: the credit functions above; history adds `return_id` / `return_number` on headers and `kind="refund"` entries; `purchase_allocations_with_cost` and `supplier_payment_with_cost` add `origin`, `return_id`, `return_number`; `supplier_refund_with_cost(sid, rid)`.

### 5. Portal (owner only, `protect()` on every response, fragments included)
| Name | Method | Path | Notes |
|---|---|---|---|
| `purchase_return_list` | GET | `purchase-returns/` | `?q&supplier&voided&page`; per-page key `purchase_returns.per_page` |
| `purchase_return_new` | GET/POST | `purchase-returns/new/` | posts `entry_key, supplier, date, credit_ref, note, credit_total?`, lists `lot[] qty[] rate_seen[]`; 302 detail / "Already saved"; 422; 409 stale, short, locked, duplicate (new entry_key); 404 bad supplier |
| `purchase_return_lots` | GET | `purchase-returns/lots/?supplier&q` | sheet fragment |
| `purchase_return_line` | GET | `purchase-returns/line/?lot&supplier` | 404 when not returnable for that supplier |
| `purchase_return_detail` | GET | `purchase-returns/<id>/` | |
| `purchase_return_void` | GET/POST | `purchase-returns/<id>/void/` | reason; GET lists the purchases that become due again; 409 banner when a refund blocks |
| `supplier_refund` | GET/POST | `suppliers/<id>/refund/` | entry_key, amount, pay_method, paid_on, reference; 302 to `#payments`; 422 |
| `supplier_refund_void` | GET/POST | `suppliers/<id>/refunds/<refund_id>/void/` | |
- Return form reuses the purchase form ids (`purchase-form`, `#pl-lines`, `#pfind`, `#supplier-select`) + `data-purchase-form data-return data-totals`; supplier is a plain select from `return_suppliers()`; `#pfind-results` `hx-disinherit`; search `hx-include="#supplier-select"`.
- `stock.js` (purchase IIFE, `data-return`): stepper max = min(`data-lot-max`, `data-variant-free` − other lines of the variant); duplicate key `data-lot`; Enter on qty opens the sheet; rate read-only (`data-rate`, not posted); changing the supplier clears the lines and searches; credit total placeholder = the sum; `[data-credit-warn]` above 1.25× (Q5) + a server `messages.warning` after save; remove the dead `data-credit-form` block left by the old supplier adjustment.
- Menu `purchase-returns`, OWNER_ONLY, under Stock, icon `undo`. Pages work on a direct load; no `<script>` in pages.
- D3: staff purchase page "Returned: n pcs" (reuse `.s-used`); owner also RET links and "From return RET-…" on return-credit allocations; staff keep "Part of a supplier payment". Supplier page (owner): Record refund (credit > 0), New return (`?supplier=`), refunds + return credits in the history (a return credit's Void links to the return void page), legacy-notes block. `supplier_payment_void` for an origin=return header redirects to the return void page.
- Ledger page / CSV: type labels; refunds in "+", returns in "−"; footer debit / credit totals; CSV types "Purchase return", "Refund received (method)".

### 6. Work packages (file ownership)
- **R2 (done 2026-12-22):** old supplier paths removed (adjustments `supplier` mode, `damaged_to_supplier`, adjustment-history filter).
- **R1a data:** `apps/stock/models.py`, `migrations/0011_purchase_return.py`, `checks.py`, `services/pay_state.py` (`check_method`), `apps/portal/stock/forms.py` (`CASH_PAY_CHOICES` only); DB-level tests `apps/stock/tests/test_return_guards.py`.
- **R1b services:** `services/{returns,refunds,credit,supplier_payments,purchase_edit,purchases,fifo,movements}.py`, `selectors/{supplier_payments,purchases}.py`; tests `return_helpers.py`, `test_returns.py`, `test_refunds.py`, `test_races_returns.py` + existing stock tests broken by the enum change.
- **R3 selectors:** `selectors/{returns,supplier_ledger}.py`; tests `test_returns_selectors.py`, `test_supplier_ledger.py` (after R1b).
- **R4a return pages:** `apps/portal/stock/{views_returns,forms_returns}.py`, `templates/portal/purchase_returns/*`; shared files owned by R4a only: `apps/portal/stock/{urls,texts}.py`, `apps/portal/{menu,selectors}.py`, `apps/portal/activity/labels.py`, `static/portal/{stock.css,stock.js}` (R4a also adds the two refund routes → `views_refunds`); tests `test_purchase_return_pages.py`, e2e `test_purchase_returns_ui.py`.
- **R4b refunds / supplier / purchase / ledger pages (parallel with R4a):** first creates `apps/portal/stock/views_refunds.py`; owns `forms.py` (RefundForm), `views_suppliers.py`, `views_supplier_pay.py`, `views_purchases.py`, `views_supplier_ledger.py`, `templates/portal/suppliers/{refund,refund_void,form,_history,ledger}.html`, `templates/portal/purchases/detail.html`; existing CSS classes only; tests `test_supplier_refund_pages.py` + updates of pay / ledger / credit page tests, e2e `test_supplier_refund_ui.py`.

### 7. Tests that must exist
- **R1:** stock + lot math and the movement linked to its line; header fields; RET numbering; refused: another supplier's lot, a voided purchase, an adjustment lot, the same lot twice, qty above the lot, reserved units on the per-variant sum, a stale rate, an excl.-IVA lot without a total, a date before the purchase; typed total kept (above 1.25× allowed); replay (same user / other user / other supplier); staff refused, owner demoted while waiting; a new purchase uses return credit (method return_credit, RET reference); `void_return` (stock back, allocations voided, reopened listed, idempotent, refused while a refund needs the credit); a voided return no longer blocks `void_purchase` / edits; AC11 (no removal, no date change, qty only down to used, a rate change leaves the return's rate); supplier change refused by service and raw UPDATE; refunds (cap, `place_credit` limited to net credit, void restores); `void_supplier_payment` refused for origin=return and when a refund needs the credit; every CHECK / trigger with raw writes, deferred errors at commit, append-only, 0011 reverse refuses; races without deadlock or oversell (return vs return on one lot, return vs `update_purchase` / `void_purchase`, `add_refund` vs `receive_purchase`, refund vs refund, `void_return` vs a trim of its allocations); pinned query counts.
- **R3:** picker filters, the free formula, one query; ledger return / refund rows, the return header never a payment; voided toggle adds 0; opening with `from`; identity closing == due − credit with returns, refunds and voids; constant queries per page.
- **R4a:** staff 403 + menu hidden; 302 / 422 / 409, replay, lot fragment 404, no-store; void page lists purchases due again; e2e 360 / 390 / 768 / 1280 (menu → Purchase returns in place, supplier → lots with rates, return 2 pcs → stock −2 / credit +€x, new purchase "Credit €x used", void → stock back / credit gone; no horizontal scroll, taps ≥ 44 px, no console errors, direct loads).
- **R4b:** net credit pill; refund 422 above credit, replay, another supplier's refund 404, void restores; pay forms never offer "Return credit" (crafted POST 422); return-credit header void → return void page; purchase page owner "From return RET-…", staff quantities only; ledger page + CSV rows / totals, formula guard on credit_ref; e2e refund flow.

### 8. Fix round 1 notes (portal pages)
- **Ledger headers:** the table, footer, print and CSV columns are now "Owed (+)" and "Paid / returned (−)" (were "Debit" / "Credit"): they read inverted for the shop's own books and "Credit" already means the supplier credit, the credit note and the credit total. One rule decides the column: `LedgerRow.adds` (purchase and refund add to what is owed).
- **Stale rate:** a line whose posted `rate_seen` differs from the lot's rate now shows "Rate changed: was €Y, now €X." on 409 and 422; the 409 banner is "A rate changed: check the marked lines, then save."
- **Return credit part on a purchase:** its Void page is never a form: staff are sent back with "Part of a supplier payment."; the owner goes to the return void page (or the supplier payment void page).

## Build notes (2026-12-22, home PC)
- **Built:** R2 (old supplier paths removed), R1a data (`stock 0011_purchase_return`), R1b services (`services/returns.py`, `refunds.py` + credit / supplier_payments / purchase_edit / purchases / fifo / movements changes), R3 selectors (`selectors/returns.py`, `supplier_ledger.py` return + refund rows), R4a return pages (`/portal/purchase-returns/…`, menu "Purchase returns" under Stock, owner only), R4b refund / supplier / purchase-detail / ledger pages. Routes were added first with view stubs so R4a and R4b ran in parallel.
- **Migration 0012 `return_guards`** (fix round 1, from the adversarial review): the deferred `stock_check_purchase_return` also ties every return line to its movements (supplier_return = −qty on the line's lot / variant; return_void = +qty once voided, none while live), a deferred trigger on movements with a return line, `stk_move_shape` forces the other links NULL on the two return shapes, and `stock_purchase_alloc_guard` refuses voiding a purchase with a live return line. `checks.check_return_credit` reports line / movement mismatches. **This PC's dev DB and e2e DB are migrated to 0012.**
- **Reviews:** architect adversarial on data + services (no blocker / major); reviewer on the return pages and on the refund / ledger / purchase pages; security-auditor (no findings). Fix round 1 = data layer (Italian payment-type labels frozen at import → lazy labels + English 0011 choices; the DB guards above) + pages (20 findings: stale rate shown per line, empty first sheet, 60-lot cut hint, list filter keeps inactive suppliers, duplicates removed, plurals, crafted posts, a11y, staff never see a RET number on an allocation's void page, Pay page preselects a cash method, ledger headers "Owed (+)" / "Paid / returned (−)", tests).
- **Small fixes found by the runs:** the lot search uses `hx-sync="this:queue last"` (a replaced request logged htmx console errors when the supplier changed fast); `void.html` binds the supplier name inside `blocktranslate`; the lot button keeps the ACQ number on one line with the date below; warning copy "This is much more than the goods cost."
- **Accepted, not changed:** the per-supplier credit check runs per allocation row at commit once a supplier has a live refund (cheap today); the ledger print emulation keeps the plan-020 left offset; a typed credit total far above the lines only warns (owner decision Q5) — a server-side confirm is proposed in `.x/.ai-suggest-me/2026-12-22-return-credit-total-confirm.md`.
- **Checks (real results):** ruff / format / mypy (195 files) / lint-imports (5 kept) / makemigrations clean. Unit in 3 parallel parts: `apps/stock` 830 passed; `apps/portal` 1540 passed, 1 skipped; the rest 4539 passed, 1 failed (the known `test_env_example_lists_every_settings_key`). e2e one file at a time: `test_purchase_returns_ui` 33/33, `test_supplier_refund_ui` 37/37, `test_supplier_pay_ui` 41/41, `test_stock_ui` 119/119, `test_spa_nav` 11/11 (after small test fixes: phones show ledger cards, so the column heads are checked from 768 px; the desktop lot button is 46 px). UI check (ui-verifier, 360 / 390 / 768 / 1280 + dark, 15 pages): no horizontal scroll, tap or console problems; staff see "Returned: n pcs" only. Lighthouse mobile: returns list 92 / 100, new return 92 / 100, refund 93 / 100 (perf / a11y).
- **Not checked in a browser:** the "Old credit notes" block (no legacy data; unit tested); staff pages at phone widths.
