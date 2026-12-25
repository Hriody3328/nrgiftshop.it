# Plan 020 — Supplier payments across several purchases
Status: **built 2026-12-22** (see Build notes at the end) · v1, v2, v3 reviewed 2026-12-21 (3 independent reviews); all owner answers given 2026-12-21 (defaults approved) · Created: 2026-12-21 · Requirement: owner 2026-12-21 (below)

> Owner (2026-12-21, paraphrased): "One supplier payment can cover several purchases. It is spread automatically
> oldest first: the older purchases are paid first and the rest goes to the newest. While entering it I can see
> which purchase gets how much, and change it. I type the supplier's amount, look at the purchase list, and when I
> tick a purchase its amount is filled in by itself. Each row shows the date, purchase no., amount and due."
>
> Owner (2026-12-21, v2): "Pay supplier may take more than is due: the extra shows as credit, and the next purchase
> of that supplier gets the credit put on it by itself on save. Payment on a purchase is always done after it is
> saved, so a later purchase's payment never clashes with the credit."

## Goal and acceptance criteria
1. A new owner screen **Pay supplier** (`/portal/suppliers/<id>/pay/`) records one payment to a supplier: date, payment type, reference, amount.
2. Under the amount, the supplier's **due purchases** are listed oldest first (date, then id): date, purchase no., total, due, and the part of this payment that goes to it. At most the **oldest 200** are listed; if there are more, a note says newer ones are hidden, and the amount cannot exceed the listed due.
3. **Spread oldest first:** typing the amount fills the rows in order with min(row due, what is left) until the amount is used up. Rows that get nothing stay unticked.
4. **Changing the spread:**
   - With an amount typed, ticking a row fills min(its due, what is left). If nothing is left, the row is ticked at 0 and the "left" line turns red. The typed amount is **never** changed by a tick.
   - With no amount typed, ticks fill each row's full due and the amount becomes their sum ("I tick the purchases I am paying").
   - Unticking clears the row. A row amount may be typed by hand (0 < amount ≤ that row's due).
   - Re-typing the amount spreads again only if no row was edited by hand. Otherwise a **Spread again** button does it.
   - A line "Placed €x of €y · €z left" is always shown. **Save** works only when placed = amount and every ticked row is > 0.
5. Saving writes one supplier payment and one purchase payment ("allocation") per ticked purchase, in one transaction. Purchase pages, the purchase list, the Due filter, pay states and reports keep reading purchase payments, unchanged. **Reports never sum `SupplierPayment.amount`**: they sum purchase payments, so nothing is counted twice.
6. A supplier payment is voided **as a whole** (owner, reason required). All its allocations are voided with it and the pay states are recomputed. A single allocation can never be voided on its own (the service refuses, not only the template).
7. The supplier page (owner only) shows the supplier's total due, a **Pay supplier** button, and its payment history, newest first:
   - supplier payments, with an expandable list "purchase no. → amount";
   - single-purchase payments (plan-018 and "Paid now"), shown as one-purchase entries;
   - voided entries struck through.
8. On the purchase page, **for the owner**, Add payment opens Pay supplier with that purchase **pre-ticked** at its full due (when the purchase has a supplier). **Staff keep today's single-purchase form** on their own purchases inside the 24 h window. Purchases with no supplier keep the single-purchase form for everyone.
9. **Supplier credit (v2).** The part of a supplier payment not placed on any purchase is that supplier's **credit**.
   - Credit = sum over live supplier payments of (amount − its live allocations). It is derived, never stored.
   - The supplier page (owner) and the Pay supplier screen show it.
   - Pay supplier may take any amount ≥ the placed sum. The unplaced rest becomes credit; the line reads "€z goes to credit".
10. **Credit is used by itself on save.** When a purchase **with a supplier** is saved (new purchase), the service places the supplier's credit on it in the same transaction, oldest supplier payment first, up to the purchase's payable. The allocations it writes keep the supplier payment's date, type and reference.
    - The save message says "Credit €x used, €y still due".
    - Credit is only placed on the new purchase being saved. It is never spread over older due purchases on its own; the owner does that with Pay supplier.
11. **Payment is always after save (v2).** The **"Paid now" section is removed from the new-purchase form**. After the save (credit placed first), the purchase page's Add payment pays the rest.
12. Confirmed purchases (plan-019) can be paid. Voided purchases are never listed.
13. **Credit comes back (v2):**
    - Voiding a purchase voids its allocations, and their money returns to the supplier payments' credit. The purchase void is then allowed; the old guard of v1 is dropped.
    - An edit that lowers a purchase's payable below what supplier payments placed on it returns the extra to credit. The newest allocations are trimmed first: the allocation is voided and a smaller one is written in its place. Single-purchase payments are never trimmed; they show Overpaid as today.
14. **D3:**
    - On the purchase page, the owner sees "Part of supplier payment of dd/mm/yyyy (€total, n purchases)" with a link.
    - Staff see only "Part of a supplier payment", with no amount and no link.
    - Pay supplier, the supplier's due and its payment history are owner only. Their selectors are named `*_with_cost`.

## Open questions for the owner (defaults in **bold**, used by this plan)
- **Q1. Who may use Pay supplier?** **Owner only** (it shows the money of every purchase of the supplier). Staff keep the per-purchase payment on their own purchases.
- **Q2. Amount above the total due?** Decided by the owner 2026-12-21: **kept as supplier credit**, placed on the next purchase by itself on save.
- **Q3. Overpaid purchase** (a later edit lowered its total): decided by the owner 2026-12-21 (v3): **all of the extra becomes supplier credit**, also when it was paid by single-purchase payments (see v3 below). Only purchases with no supplier still show Overpaid.
- **Q4. Only confirmed purchases payable?** Decided by the owner 2026-12-21: **no — every purchase with something due can be paid**, confirmed or not.
- **Q5. Deactivated supplier:** **can still be paid** (old debts must be settled).
- **Q6. A purchase holding part of a supplier payment:** it **can be voided** (its part returns to credit). Its **supplier cannot be changed** while it holds a part.
- **Q7 (v2). Credit refund:** the supplier gives cash back. **Not built.** The owner voids the supplier payment and enters a new one for the right amount.
- **Q8 (v2). Purchases with no supplier** cannot use credit. **Yes.**

## Approach
- **Data:** a header `SupplierPayment` and the existing `PurchasePayment` rows as allocations, linked by a new nullable FK `PurchasePayment.supplier_payment`. Old payments keep NULL. Each allocation copies the header's `paid_on`, `method` and `reference`.
- **DB invariants** (a deferred constraint trigger, checked at commit, on both tables):
  - a live header's live allocations sum to **at most** its amount (v2: the rest is credit);
  - a voided header has no live allocations;
  - an allocation's purchase has the header's supplier (checked at insert);
  - an allocation's paid_on / method / reference equal the header's.
- **Append-only:** `SupplierPayment` gets the plan-018 trigger (only the void columns may change, once). The existing `PurchasePayment` trigger stays.
- **Stale dues:** each posted row carries `due_seen` (the due drawn on the page). Under the locks, if any ticked row's current due ≠ `due_seen`, the service raises StaleEditError (409). The page is drawn again with fresh dues, keeping the user's ticks and typed amounts where they still fit. It never re-spreads on its own. `updated_at` is **not** used (confirm and note edits change it and would cause false 409s).
- **Idempotency:**
  - `SupplierPayment.entry_key` is unique.
  - A replay by the same user for the same supplier returns the first payment unchanged, even with a different body.
  - Another user or another supplier gets DuplicateEntryError (409).
  - Allocation keys are `uuid5(header.entry_key, str(purchase_id))`.
- **Lock order** (new, documented next to H4 in plan-004):
  1. the Supplier row with `select_for_update(no_key=True, of=("self",))`. The `no_key` avoids a deadlock with `update_purchase`'s FK check, which takes `FOR KEY SHARE` on the supplier.
  2. Then the ticked purchases in **one** query, id ascending.
  - `void_supplier_payment` uses the same order.
- **Guards and changes in existing services:**
  - `void_payment` raises LockedError for an allocation ("This is part of a supplier payment: void that payment").
  - `update_purchase` refuses a supplier change, including to none, while the purchase has a live allocation. When the payable falls below the allocated sum, it trims allocations back to credit (AC13).
  - `void_purchase` voids the purchase's allocations with it (their money returns to credit, AC13).
  - `receive_purchase` places the supplier's credit (AC10). The `payment` argument and the "Paid now" form section are removed (AC11).
- **Credit rule and the global lock order (v2, fixed by review 2):**
  - The order is **Supplier (`no_key`) → Purchase(s) id asc → stock → lines/lots → PurchasePayment rows**.
  - `receive_purchase` takes the Supplier row lock **first**, before `lock_stock`. Credit is placed only after `_insert_header` succeeds, so the loser of an entry_key race places nothing.
  - Credit is **consumed** only under the Supplier lock. It **grows** (void, trim) without it, and growing cannot oversell.
  - The deferred trigger only reads. It is a last check, not the concurrency guard: the rule "sum ≤ amount" holds because every credit-consuming action holds the Supplier lock and a trim only lowers the sum.
- **Performance:** pay states are recomputed with one `with_money` query over the ticked ids, and only the rows whose state changes are written. Query counts are pinned in tests.
- **Rejected:** a supplier balance/ledger without per-purchase rows (it breaks Due, filters, pay states, reports). Also rejected: a bare `batch` UUID on PurchasePayment with no header (no place for the void reason or for the owner's typed amount, and a harder supplier history).

## Work packages (non-overlapping files)
1. **Model + migration** `apps/stock/models.py`, `apps/stock/migrations/0008_supplier_payment.py`:
   - the `SupplierPayment` model;
   - the FK + index on `PurchasePayment`;
   - the triggers above (RunSQL with reverse).
2. **Services:**
   - `apps/stock/services/supplier_payments.py` (new):
     - `pay_supplier(supplier_id, *, actor, entry_key, paid_on, method, amount, reference, allocations: Sequence[Allocation(purchase_id, amount, due_seen)])`;
     - `void_supplier_payment(id, *, actor, reason)`.
   - `apps/stock/rules.py`: `spread_oldest_first(amount, dues) -> list[Decimal]`, pure, the same rule as the JS. The server uses it to draw the default spread.
   - Guards: `purchase_payments.py` (void_payment), `purchase_edit.py` (supplier change), `purchases.py` (void_purchase).
   - `pay_state.py`: `insert_payment(..., supplier_payment=None, entry_key=...)` and a batch pay-state refresh.
3. **Selectors** `apps/stock/selectors/supplier_payments.py` (new, `*_with_cost`):
   - `due_purchases_with_cost(supplier_id, limit=200)`;
   - `supplier_due_with_cost(supplier_id)`;
   - `supplier_history_with_cost(supplier_id)`, which merges headers and single payments.
4. **Portal:**
   - `apps/portal/stock/views_supplier_pay.py` (new): pay GET/POST with `?purchase=<id>`, and void GET/POST, both owner only;
   - `forms.py` (`SupplierPayForm`, posted rows `purchase[]`, `amount[]`, `due_seen[]`);
   - `urls.py`, `texts.py`, `apps/portal/activity/labels.py`;
   - in `views_purchases.py` the detail context: an owner Add payment link, and the allocation text by role.
4b. **New-purchase form** `templates/portal/purchases/form.html`, `apps/portal/stock/forms.py`, `views_purchases.py`: remove the "Paid now" section, show "Supplier credit €x will be used" when the chosen supplier has credit (owner), and the save message of AC10.
5. **JS** `static/portal/supplier-pay.js` (new, loaded by the base, set up on `htmx:load`):
   - integer cents throughout;
   - the rules of AC4;
   - keeps the placed/left line and the Save state.
   - Without JS, the server's default spread is drawn and the rows can be typed.
6. **Templates:**
   - new: `suppliers/pay.html`, `suppliers/payment_void.html`, `suppliers/_history.html`;
   - changed: `suppliers/form.html` (owner due + button + history), `purchases/detail.html` (allocation text and link, no Void link on allocations).
7. **Tests:**
   - `apps/stock/tests/test_supplier_payments.py`: rules, service, DB triggers, guards, replays, query counts, races;
   - `apps/portal/tests/test_supplier_pay_pages.py`;
   - `tests/e2e/test_supplier_pay_ui.py`.

## UI (phone first, 360 px)
- **Pay supplier** (one column):
  1. header "Pay <supplier>" + "Due €x";
  2. card: Amount (48 px, decimal keypad), Date (date picker), Payment type (segmented), Reference;
  3. "Placed €x of €y · €z left": sticky above the bottom bar, red when ≠ 0, with Spread again;
  4. purchase rows oldest first. Each row is a card: checkbox (44 px) · date · purchase no. · Total · Due, with the amount box (48 px) under it. An excl.-IVA purchase without a bill total is greyed, cannot be ticked, and notes "Set the bill total first";
  5. Save / Cancel.
- **768 px and up:** a table ☐ | Date | Purchase no. | Total | Due | Pay now. From 1024 px the amount card sits beside it and stays in view.
- **Supplier page** (owner): a "Due €x" pill and the Pay supplier button at the top; a "Payments" section.
- **Purchase page:** the allocation text by role (AC11), and no Void link on allocations.

## Data / migrations
- `0008_supplier_payment` is additive and reversible: a new table, a nullable column + index on `stock_purchasepayment`, the triggers. No backfill.

## Risks
- **Concurrent payments to the same purchases:** row locks + `due_seen` make the second one fail with 409. It can never overpay.
- **Deadlocks:** the documented lock order + `no_key` on the supplier, proven by a race test against `update_purchase` (supplier → S).
- **Edits after payment** lower a purchase's total → that purchase shows Overpaid (Q3). The supplier header still balances, because allocations do not change.
- **Rounding:** cents in the JS, Decimal on the server, all re-checked.

## Verification
- `uv run --with pytest-xdist pytest apps/stock apps/portal -n 6 -q -p no:randomly`; ruff, format, mypy, lint-imports, `makemigrations --check`.
- Named tests (v2 additions):
  - an overpayment becomes credit;
  - a new purchase uses the credit (oldest payment first, capped at payable);
  - void purchase → its part returns to credit;
  - edit lowering the total → the part is trimmed back to credit;
  - two purchases saved at once for one supplier → the credit is never used twice;
  - the new form has no Paid now section.
- Named tests:
  - a direct POST void of an allocation → refused;
  - a supplier change on a purchase with an allocation → refused;
  - void_purchase with an allocation → refused;
  - a race of `pay_supplier` against `update_purchase` (supplier → S) → no deadlock;
  - stale `due_seen` → 409;
  - a replay with a different body → the first payment;
  - the DB trigger refuses a mismatched sum and a voided header with live allocations;
  - staff → 403 on Pay supplier and no money on the supplier page;
  - query counts.
- e2e at 360/390/768/1280:
  - type an amount → oldest-first spread;
  - tick / untick / type a row / Spread again;
  - save → each purchase shows its part;
  - void → all parts voided;
  - no horizontal scroll, taps ≥ 44 px, no console errors, no reload.
- A second independent review of the built code before it is called done.

## Review 2 (v2 credit) — fixes adopted 2026-12-21
1. **Lock order:** the global order is in the Credit rule above. Race test: `receive_purchase` vs `pay_supplier` vs `update_purchase` on shared variants and one supplier.
2. **Allocation keys:**
   - Pay-supplier rows: `uuid5(header.entry_key, f"{purchase_id}:{n}")`, where n counts that header's rows on that purchase, voided ones included.
   - Credit and trim rows: `uuid4`.
   - All of them count against `MAX_PAYMENTS`. At the cap, credit placing stops for that purchase, and an edit that would trim is refused.
3. **`void_supplier_payment`:**
   - Lock the header with `no_key=True, of=("self",)`.
   - Under the Supplier lock: read the purchase ids of its live allocations, lock those purchases (id asc), then **re-select** the live allocations FOR UPDATE and void them. A trim may have replaced a row in between.
   - The void page lists every purchase it makes due again, with amounts. The log holds the ids.
4. **Trim rule (exact):**
   - excess = max(0, live paid − payable);
   - trim min(excess, live allocated by supplier payments), newest allocation first;
   - a single-purchase payment's extra stays Overpaid;
   - an edit that **raises** the payable never places credit. Credit is placed only on new purchases (AC10).
5. **Receive replay:** the save message "Credit €x used" is read from the purchase's stored allocations, never recomputed. Test: a replay after the credit changed shows the same message and adds no rows.
6. **D3:**
   - Staff saving their purchase see "€x paid from supplier credit, €y still due".
   - Staff never see the supplier's remaining credit.
   - The "credit will be used" hint on the form is for the owner only.
7. **Removing "Paid now"** (WP 4b and 7) touches about 100 uses in 24 files:
   - `receive_purchase(payment=...)` / `PaymentInput`;
   - `_clean_payment` / `_pay_on_entry` are deleted; the bill_total check before any lock stays;
   - files: `apps/stock/tests/test_purchase_payments.py`, `apps/portal/tests/test_purchase_payment_pages.py`, `tests/e2e/test_stock_ui.py`, `apps/stock/management/commands/seed_demo_stock.py`, `apps/portal/stock/forms.py`, `templates/portal/purchases/form.html`, plan-018 notes.
   - New purchases start `unpaid`; `refresh_pay_state` runs after the credit is placed. `untracked` is not affected.
8. **Reports by date (Q9):**
   - cash out by date = live supplier payment headers' amount (on their paid_on) + live single-purchase payments;
   - allocations are used only for per-purchase due, never for cash-out totals;
   - so credit counts on the day it was paid, and placing it later never changes a past month.

- **Q9. When is credit money counted in cash-out reports?** **On the day it was paid** (default above).

## v3 (owner 2026-12-21): supplier ledger, and overpaid → credit

### A. Overpaid always becomes supplier credit
- Supplier credit lives in one place: the unplaced part of live supplier payment headers. So a single-purchase payment's extra is **converted** when an edit makes the purchase overpaid. The conversion happens in the same transaction and under the same lock order:
  1. trim supplier-payment allocations first (Review 2, item 4);
  2. if paid still > payable, take the newest single-purchase payments;
  3. void each one, re-insert it at the amount that still fits (if > 0, same date, type and reference, new uuid4 key);
  4. write the cut-off part as a new `SupplierPayment` header (supplier = the purchase's supplier, paid_on / method / reference of the voided payment, `origin = "overpaid"`, a link to the purchase) with no allocations. That header is credit.
- **Void of such a header** is allowed (owner): the credit disappears and the original payment stays voided. The void page says that the money was a refund-type correction.
- Purchases **without a supplier** cannot hold credit: they still show Overpaid (plan-018).
- Changing a purchase's supplier is refused while it holds supplier-payment allocations (v1). It is **also refused while it is overpaid**, so the credit cannot land on the wrong supplier.
- Tests:
  - an edit lowers the total of a purchase paid by single payments → the payment is cut, a credit header appears, the pay state is "paid";
  - the next new purchase uses that credit;
  - void of the credit header;
  - the ledger balance is unchanged by the conversion.

### B. Supplier ledger (report)
- **Page** `GET /portal/suppliers/<id>/ledger/?from=&to=` (owner only), linked from the supplier page and from the Reports menu (supplier picker).
- **Rows, date order** (ties: purchases before payments, then id):
  - **Purchase (+)**: each live purchase of the supplier, on its `date`, amount = payable (bill total, else the lines). Purchase no. and invoice no.
  - **Payment (−)**: each live supplier payment header on its `paid_on` (amount = what was paid, including any credit part). Also each live single-purchase payment (not an allocation) of the supplier's purchases. Type and reference. A header expands to "purchase no. → amount" and "credit €x".
  - **Purchase return (−)**: reserved for plan-021 (not built yet).
  - Voided purchases and payments are left out. A "show voided" toggle lists them struck through, with no effect on the balance.
- **Balance:** a running sum (+ purchases, − payments). The footer shows Total purchases, Total paid and the final line **Due €x** (balance > 0) or **Credit €x** (balance < 0).
  - With `from`, an **Opening balance** row sums everything before it.
  - Without `from`, the opening balance is 0.
- **Consistency:** the final balance must equal (supplier total due − supplier credit). A test asserts this on mixed data: spreads, credits, voids, edits, conversions.
- **How it is computed:** a **query**, never a stored ledger table.
  - It is a `UNION ALL` of the three row kinds for one supplier, with `SUM(amount) OVER (ORDER BY date, kind, id)` for the running balance, plus one aggregate for the opening balance. In the ORM: `Window(Sum(...))` over a union, or raw SQL in the selector with parameters only.
  - Edits and voids are therefore always reflected, with nothing to keep in sync.
  - It uses the existing indexes (`stk_purchase_supplier`, and a new `PurchasePayment(purchase_id, paid_on)` index if the plan shows a need).
  - Rows are paged, 100 per page; the opening balance is carried across pages.
- **Files:** `apps/stock/selectors/supplier_ledger.py` (`ledger_with_cost(supplier_id, date_from, date_to, page)`), `apps/portal/stock/views_supplier_ledger.py`, `templates/portal/suppliers/ledger.html`, `ledger.csv` (a CSV download, owner, same rows, formula-injection safe), a print stylesheet (A4). _(CSV and print stylesheet superseded by plan-025: Excel/PDF, no CSV.)_
- **Phone (360 px):** a summary card at the top (Opening, Purchases, Paid, Due/Credit), then one card per row: date · type pill · no./reference, the amount (+ red / − green) and "Balance €x" under it. **768 px and up:** a table Date | Type | No. / Ref | Owed (+) | Paid / returned (−) | Balance (renamed in plan-021 fix round 1: "Debit | Credit" read inverted for the shop's own books and "Credit" already meant three other things; same names in the footer, print and CSV), with a sticky header and the totals row at the foot.
- **Tests:**
  - the order and the running balance;
  - the opening balance with `from`;
  - voided rows left out, and shown with the toggle;
  - the balance identity (above);
  - CSV escaping;
  - staff → 403;
  - query count (constant per page).

## Review 3 (v3) — fixes adopted 2026-12-21
1. **Untracked purchases** (plan-018 `untracked`, made before payments were tracked) are **left out of the ledger**. A note says "n older purchases are not tracked". Otherwise the balance identity breaks (Q10).
2. **Existing overpaid purchases:** a one-time command `convert_overpaid` (actor SYSTEM, logged) converts every live overpaid purchase that has a supplier. It runs once after deploy, with the owner's OK (Q11).
3. **Voiding a purchase keeps the cash.** `void_purchase` turns the purchase's live single payments into `origin="overpaid"` credit headers, one per payment, with the same date, type and reference. This replaces plan-018's "a void voids its payments". The money really paid stays in the ledger as credit (Q12).
4. **Supplier change rule (replaces the v1 and v3 rules):** a purchase's supplier cannot be changed while it has **any** live payment. Exception: none → a supplier.
5. **Conversion details:**
   - one header per cut payment, entry_key uuid4, created_by = the editor;
   - re-inserts count toward MAX_PAYMENTS, and at the cap the edit is refused;
   - staff save messages never mention credit (D3).
6. **Locks:**
   - the conversion never does `select_for_update` on Supplier (credit only grows); every Supplier lock in the plan is `no_key`;
   - the header FK takes only FOR KEY SHARE, which does not conflict;
   - the Review 2 race test gains a conversion running against `pay_supplier` and `receive_purchase`.
7. **Ledger SQL:**
   - raw SQL in the selector with `params` only (no f-strings): the ORM cannot annotate a `.union()`;
   - the inner query computes `SUM() OVER (ORDER BY date, kind, src, id)` over all rows of the supplier from `from` (or the start) to `to`, plus the opening balance;
   - the outer query does LIMIT/OFFSET, so the carried balance is right on every page;
   - `src` = purchase / header / single, because ids of different tables can be equal;
   - voided rows (toggle) add 0.
8. **CSV:**
   - amounts are plain numbers in separate Purchase and Payment columns and are never escaped;
   - only text cells (invoice no., reference, names) that start with = + - @ TAB CR get the `'` guard;
   - Italian Excel format: `;` separator and decimal comma (Q13);
   - download links get `hx-boost="false"`.
9. **Smaller points:**
   - the identity test runs without `to`;
   - a header's "credit" is labelled "credit now";
   - an excl.-IVA purchase without a bill total is marked "bill total missing" (its payable is the lines without IVA);
   - new indexes `SupplierPayment(supplier_id, paid_on)` and `PurchasePayment(purchase_id) WHERE supplier_payment_id IS NULL AND voided_at IS NULL`.
10. **Cash-out by date stays right:** void(X) + fitting part + header(cut part) on the same paid_on adds up to X. Test.

- **Q10.** Untracked purchases: **left out of the ledger, with a note.**
- **Q11.** Convert the existing overpaid purchases once, after deploy: **yes.**
- **Q12.** Voiding a purchase turns its paid cash into supplier credit: **yes.**
- **Q13.** CSV for Italian Excel (`;` and decimal comma): **yes.**

## Build notes (2026-12-22, home PC)
- **Data:** `stock 0008_supplier_payment` (SupplierPayment with `origin` payment / overpaid and `source_purchase`; `PurchasePayment.supplier_payment`; append-only + insert + deferred invariant triggers; its reverse refuses while supplier payments exist) and `stock 0009_purchase_alloc_guard` (BEFORE UPDATE trigger: a purchase holding a live allocation cannot change supplier, except from none, or be voided before its allocations are).
- **Services:** `apps/stock/services/supplier_payments.py` (`pay_supplier`, `void_supplier_payment`), `apps/stock/services/credit.py` (`lock_supplier`, `place_credit` on receive, `void_purchase_payments`, `release_excess` = trim + overpaid conversion; it exists to avoid an import cycle), changes in `purchases.py` (receive: Supplier lock first, credit after the header insert; "Paid now" removed; void keeps cash as credit), `purchase_edit.py` (supplier-change rule, release_excess), `purchase_payments.py` (an allocation cannot be voided alone), `suppliers.py` (Supplier locks are `no_key`). Command `convert_overpaid [--dry-run]` (actor SYSTEM; voids stamped with the first active owner because the DB requires `voided_by`).
- **Selectors:** `apps/stock/selectors/supplier_payments.py` (due list, due, credit, history, allocations), `apps/stock/selectors/supplier_ledger.py` (raw SQL, one statement for rows + running balance + totals; `overpaid_count` and `untracked_count` notes).
- **Portal:** Pay supplier `/portal/suppliers/<id>/pay/` (`?purchase=` pre-ticks; opened from the supplier page the amount is empty and nothing is ticked, the owner's words), its void page, the supplier page (Due / Credit pills, Pay supplier, Ledger, Payments history), the ledger `/portal/suppliers/<id>/ledger/` + `ledger.csv` (`;`, decimal comma, BOM) + picker `/portal/reports/supplier-ledger/` (Reports menu, owner only), the new-purchase form (no "Paid now"; owner hint "Supplier credit €x will be used"; save toast "Credit €x used, €y still due"), the purchase page (part text by role; untracked purchases keep the single-purchase form), `static/portal/supplier-pay.js` (integer cents, AC4 rules).
- **Deviations from the text:** allocations voided by a supplier-payment void carry the neutral reason "Supplier payment voided" (the owner's text stays on the header; staff can see allocation rows); a `?purchase=` that is not in the listed rows (untracked, beyond 200, nothing due) goes to its own pay page / purchase page; with more than 200 due purchases the amount cannot exceed the listed due (AC2); an unticked row with a typed amount is a 422.
- **Reviews of the built code:** reviewer (1 Major: untracked purchases could not be paid by the owner; 3 Minor; 1 Nit), security-auditor (3 Low: no-store on the supplier page and the purchase form; staff credit probe), architect adversarial money review (no Blocker; 2 Major: a 500 on the purchase page after a void + supplier removal, the untracked case; 9 Minor). Fix round 1 fixed all of them except the staff credit probe (owner decision, `.x/.ai-suggest-me/2026-12-22-plan020-staff-credit-probe.md`). The adversarial review's Q-A (plan-018 voided purchases' cash) does not apply: plan-018 was never deployed (the VPS runs 93c274f).
- **UI check (ui-verifier, 2026-12-22):** ledger (default / voided / from / empty, light + dark), picker, supplier strip, new-purchase credit hint at 360 / 390 / 768 / 1280: no horizontal scroll, tap targets, no console errors; in-place navigation (`window.__spa`) Reports -> picker -> ledger -> back; CSV (BOM, `;`, decimal comma); print + A4 PDF; staff 403 on ledger / CSV / picker. Lighthouse mobile: Pay supplier 92 / 95 / 100, ledger 92 / 94 / 100 (perf / a11y / best practices).
- **Review 4 (architect, second pass on fix round 1):** no Blocker / Major. Fix round 2:
  - `stock 0010_allocation_not_on_voided`: the allocation insert guard also refuses a voided purchase (0009 guards the other direction). Its reverse refuses while supplier payments exist, so `migrate stock 0007` stops before any guard is dropped (each migration commits on its own). Tests in `test_supplier_guards.py`.
  - `place_credit` caps by the rows already on the purchase (`MAX_PAYMENTS - existing`), not only by 50; no extra query when the supplier has no credit.
  - UI: the date picker's shown input is `role="combobox"` (Lighthouse `aria-allowed-attr`); the ledger prints the "Purchases paid" list of a closed row (`::details-content`) and a small "credit now"; the CSV no longer repeats the payment type in "No. / Ref"; "1 line · n pcs" (singular) on the supplier and purchase pages.
  - Accepted, not changed: a crafted owner POST may tick a purchase that the page did not list (beyond 200, or untracked). The service still checks supplier, void, due and the cap, so no money is at risk; refusing it in the view broke the replay of a double-submit (a paid purchase leaves the list). The ledger's "purchases paid / credit now" expansion is read in a second statement (display only; the balance is never affected).
- **Open for the owner:** the staff credit probe (keep / owner-only credit placing / hide from staff); run `convert_overpaid` once after the deploy (Q11, yes) — `--dry-run` first.

