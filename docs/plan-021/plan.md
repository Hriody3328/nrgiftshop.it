# Plan 021 — Purchase returns (goods back to the supplier, as supplier credit)
Status: planned · adversarial review done 2026-12-21 (fixes below); all owner answers given 2026-12-21 (defaults approved) — build after plan-020 · Created: 2026-12-21 · Depends on: **plan-020** (supplier credit, ledger)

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
