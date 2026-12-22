# Plan 018 — Purchase payments (transaction no, payment type, paid, due)
Status: v1.1, **built + reviewed + verified 2026-12-20** (reviewer + security-auditor, one fix round; not committed yet). The adversarial review (architect) of 2026-12-20 approved it with the changes below. **The v1.1 section overrides the text after it.** · Created: 2026-12-20 · Requirement: owner 2026-12-20: "a purchase needs a transaction no, a payment type and a payment amount; when something is due, show the due, and colour it"

## v1.1 review amendments (override the v1.0 text below)
**Migration (R1, R12, R20, R21)**
- One SQL helper, `stock_purchase_format_number(n bigint, at timestamptz)`, is used by both the backfill and `stock_purchase_next_number()`.
- After the backfill: `setval(seq, GREATEST(n, 1), n > 0)`, so an empty database still migrates.
- A T39-style migration test inserts rows at 0005, including one created on 31 Dec late in the evening, Rome time. It then migrates forward and checks:
  - the numbers are in id order;
  - the year is the Rome year;
  - every old row is `untracked`;
  - the next number is n + 1;
  - migrating back and forward again works.
- Payment trigger: BEFORE UPDATE compares `to_jsonb(NEW)` with `to_jsonb(OLD)`, each minus the three void columns. It refuses any change once voided. No DELETE.
- A trigger refuses any change to `Purchase.number`.
- `pay_state` is added with default `untracked`, which fills the existing rows. The model default `unpaid` is applied by Python only. No `stk_purchase_due` index.

**States (R2, R3, R19)**
- Stored values: `untracked` / `unpaid` / `partial` / `paid` (`paid` covers paid ≥ payable).
- *Overpaid* is not stored. It is worked out from the amounts, only for D3 viewers, and shown amber. Staff outside D3 see "Paid".
- `pay_state` is **frozen at void**. Every reader treats `voided_at IS NOT NULL` as "no payment mark": the template, the row classes, `pay_summary`, `due_sum` and the Due card.

**Excl. IVA (R4)**
- `add_payment` (and the pay page) refuses with "Set the bill total first" when the purchase's rates exclude IVA and it has no bill total.
- `receive_purchase` requires a bill total for an excl. IVA purchase.
- `update_purchase` refuses only when an existing bill total is being cleared on an excl. IVA purchase.

**Services (R5, R6, R10, R16, R17, R22, R23)**
- New leaf module `services/pay_state.py`, which imports only models, rules and `_common`. It holds:
  - `money_state`;
  - `refresh_pay_state`;
  - `insert_payment`;
  - `void_live_payments`;
  - `check_payment_amount`.

  `purchases.py`, `purchase_edit.py` and `purchase_payments.py` import it.
- `add_payment`:
  - looks up the replay again after the lock and `fresh_actor`, before the window and due checks;
  - a key that belongs to another purchase of the same author → 409 `DuplicateEntryError`;
  - a `paid_on` error goes under the key `paid_on`;
  - at most 50 payments per purchase, voided ones included.
- `add_payment` and `void_payment` bump `Purchase.updated_at` together with `pay_state`, so an open void or edit form gets a 409.
- A second void of the same payment redirects with "Already voided".
- Payable ≥ MAX_CREDIT → ValidationFailed. Amounts go through `check_credit` and must be > 0.
- `receive_purchase` checks the bill total and the payment against the input lines **before** the lock, so a 422 burns no number.

**First payment (owner question 1 of the review; decided for safety)**
- The form has **no preselected choice**. The user must tap *Paid in full* / *Part* / *Not paid yet*, so a careless save never records cash that was not paid.
- `seed_demo_stock` passes "full".

**Selectors (R7, R14, R18)**
- The lines total and the paid sum are separate `Subquery` expressions in one helper. `money_state`, `pay_summary_with_cost` and `due_sum_with_cost` reuse it, so lines and payments are never joined.
- A test uses 2 or more lines and 2 or more payments, one of them voided.
- The list uses `pay_summary_with_cost` instead of `totals_with_cost`.
- `due_sum_with_cost(q, supplier_id)` follows the same search as the count.
- The payment cell shows the **amount to pay**. The detail shows "Lines total" and "Bill total" when they differ.

**Views (R8, R9, R15)**
- The payment-void page reads the payment by `purchase_id` and `pk` together (404 otherwise).
- On the pay, payment-void, purchase-void and edit pages, the money context is built only when `_may_see_costs` is true at the moment of rendering.
- A test covers a POST error from a staff author whose window has expired, using a unique amount string.
- The purchase-void page lists the payments it will void.
- Supplier-payment forms stay boosted (the `hx-boost="false"` rule is for customer checkout and payment only).
- The e2e test clicks into the pay and void-payment pages and asserts no reload.

**Safety net (R11)**
- `checks.check_purchase_pay_state()`: one SQL statement recomputes the state of non-voided purchases and lists mismatches. It is registered with the hourly `stock_check`.

**Docs (R25)**
- A plan-004 S2 note: a payment *status* is not money, and staff may see it.
- `bill_total` is added to `texts._FIELD_LABELS`. `rules.can_change_payments` is dropped (it would only repeat `edit_window_open`).

**Left for the owner (not built)**
- R13: an old (`untracked`) purchase starts tracking only with its first payment. There is no "nothing paid yet" switch, because the data before this plan is preview data.
- Supplier credits do not lower the due. The owner edits the bill total instead.

Owner answers (2026-12-20, all three defaults):
1. **Transaction no** is made by the system, like order numbers: `ACQ-2026-000045`. Old purchases get one too. Search finds it. A payment may carry its own bank / card reference (free text).
2. **Paying later in parts.** A purchase has payments (date, type, amount, reference). Due = amount to pay − live payments. When nothing is due, the colour goes.
3. **Who sees amounts: the cost rule (S2 / D3).** The owner, and the author for 24 h, see amounts. Other staff see only the colour and a "Due" / "Paid" mark, never an amount. After the entry, only people inside the edit window (the owner, or the author for 24 h) add or void payments.

## Goal and acceptance criteria
- A1. Every purchase has a unique `number` `ACQ-<year>-<6+ digits>` from one Postgres sequence (never reset; the year is the Rome year of creation, display only). Existing purchases are numbered in id order by the migration. The list search matches it.
- A2. The new-purchase form has a **Payment** section: *Paid in full* (default) / *Part* (amount) / *Not paid yet*, a payment type (Cash, Bank transfer, Card, Cheque, Other), an optional reference, and an optional **bill total**. The purchase and its first payment are saved in one transaction.
- A3. Amount to pay (`payable`) = `bill_total` when set, else the sum of the live lines (qty × unit cost). When the shop types rates **excl. IVA** the bill total is required (the lines leave IVA out, the supplier is paid with it).
- A4. The detail page lists the payments (date, type, reference, amount, who; voided ones struck through) and shows Total / Paid / Due. *Add payment* and *Void payment* pages exist for people inside the edit window. A payment never makes the paid sum go above the amount to pay (checked under the purchase row lock).
- A5. The list shows the number under the supplier, and in the last column the total, "Paid €x · type" and a red **Due €y** pill (amounts only on rows the viewer may see, D3). A row with something due is coloured. A new **Due** filter card counts purchases with something due; for the owner it also shows the sum due.
- A6. Voiding a purchase also voids its live payments (same time and reason). A purchase edit that changes the total re-computes the state; a total below the paid sum shows **Overpaid** (amber), never a negative due.
- A7. S2 holds: public selectors select no money column (`unit_cost`, `bill_total`, payment `amount`); staff pages outside D3 contain no amount. Payments are append-only (DB trigger): only the void columns may change, once.
- A8. Mobile first (D0009) and boosted navigation (D0011) for the new pages; IT translations; history lines for the owner.

## Approach
**Denormalised payment state.** `Purchase.pay_state` (`untracked` / `unpaid` / `partial` / `paid` / `overpaid`) is written by the services, under the Purchase row lock, every time the lines, the bill total or the payments change. The list, the filter card and the staff colour read this column, so public selectors stay free of money columns (S2) and the Due filter is one indexed condition.

`untracked` = purchases made before this plan (the migration sets it). They show no payment mark and are not "due". The first payment row (live or voided) on such a purchase turns tracking on for good.

**Payments are a ledger.** `PurchasePayment` rows are never updated except by a void (a trigger enforces it) and never deleted. Corrections are void + new payment.

Rejected alternatives:
- **Paid amount as a field on Purchase.** Rejected: the owner wants instalments with a type and a reference each, and the history of who paid what.
- **Computing the due on every list request.** Rejected: staff need the colour, and computing it in a public selector would select cost columns (S2).
- **Back-filling old purchases as "paid" with fake payment rows.** Rejected: invented money records.

## Work packages (non-overlapping files)
**WP1 — data + rules + services (backend)**
- `apps/stock/models.py`:
  - `Purchase.number`: CharField(20), unique, `db_default=Func("stock_purchase_next_number")`.
  - `Purchase.bill_total`: Decimal(12,2), null, CHECK `0 <= bill_total < MAX_CREDIT`.
  - `Purchase.pay_state`: CharField(10), choices `PayState`, default `unpaid`, CHECK in the choices.
  - Index `stk_purchase_due` on (`pay_state`, `-date`, `-id`), partial: `voided_at IS NULL`.
  - New `PurchasePayment`:
    - `purchase`: FK PROTECT, related `payments`;
    - `paid_on`: date;
    - `method`: choices `SupplierPayMethod` = cash / bank_transfer / card / cheque / other;
    - `amount`: Decimal(12,2), CHECK `0 < amount < MAX_CREDIT`;
    - `reference`: CharField(80), blank;
    - `entry_key`: UUID, unique;
    - `created_by`, `created_at`;
    - `voided_at`, `voided_by`, `void_reason`: the same pair and reason CHECKs as Purchase;
    - index (`purchase`, `paid_on`, `id`).
- `apps/stock/migrations/0006_purchase_payments.py`, steps:
  1. Create the sequence and the function. The format is the same as `orders_next_number` with the prefix `ACQ-`.
  2. Add `number` as null.
  3. RunSQL backfill: `row_number() over (order by id)`, the Rome year of `created_at`, then `setval` to the count.
  4. Alter `number` to NOT NULL, unique, with `db_default`.
  5. Add `pay_state` with default `untracked` so existing rows get it, then alter the default to `unpaid`.
  6. Add `bill_total`.
  7. Create `PurchasePayment`.
  8. Add triggers:
     - no DELETE on `stock_purchasepayment`;
     - BEFORE UPDATE refuses any change to a column other than `voided_at`, `voided_by_id` and `void_reason`;
     - BEFORE UPDATE refuses any change once `voided_at` was set.

  Reverse: drop everything.
- `apps/stock/rules.py` (pure):
  - `payable(bill_total, lines_total) -> Decimal`.
  - `pay_state(payable, paid, tracked) -> PayState`, where:
    - not tracked → `untracked`;
    - paid ≥ payable → `paid` (payable 0 included);
    - paid > payable → `overpaid`;
    - paid > 0 → `partial`;
    - otherwise `unpaid`.
  - `due(payable, paid) = max(payable − paid, 0)`.
  - `can_change_payments(...)` = `edit_window_open`.
- `apps/stock/services/purchase_payments.py` (new):
  - `PaymentInput(method, amount: Decimal | None, full: bool, reference: str)`.
  - `money_state(purchase_id) -> (payable, paid)`: reads under the caller's lock.
  - `refresh_pay_state(purchase)`: tracked = the state is not `untracked`, or a payment row exists; updates only when the state changed.
  - `add_payment(purchase_id, *, actor, entry_key, paid_on, method, amount, reference)`:
    - S5-style replay scoped to the author;
    - locks the Purchase row and re-reads the actor;
    - checks `check_may_change` (window, not voided);
    - date: not in the future, at most `STOCK_PURCHASE_MAX_AGE_DAYS` old;
    - method in the choices; reference ≤ 80 characters on one line;
    - 0 < amount ≤ due, else ValidationFailed `amount` (the due is in the message only through the view, which already passed D3);
    - due 0 → LockedError "Nothing is due";
    - insert in a savepoint (UNIQUE `entry_key` race), refresh, log `stock.purchase_payment_added` {payment_id, method, amount, paid_on}.
  - `void_payment(purchase_id, payment_id, *, actor, reason)`:
    - lock the Purchase and check `check_may_change`;
    - lock the payment row (it must belong to the purchase and be live);
    - set the void columns, refresh, log `stock.purchase_payment_voided` {payment_id, amount}.
- `apps/stock/services/purchases.py`:
  - `receive_purchase(..., bill_total=None, payment: PaymentInput | None = None)`:
    - after the lines, compute payable;
    - excl. IVA without a bill total → ValidationFailed `bill_total`;
    - full → amount = payable (skip when 0);
    - part → 0 < amount ≤ payable, else ValidationFailed `pay_amount`;
    - insert the payment (paid_on = purchase date, entry_key uuid4) and refresh;
    - the `stock.purchase_created` log gains `bill_total` and `payment` {method, amount}.
  - `void_purchase`:
    - void the live payments (same `now`, `voided_by` and reason);
    - refresh;
    - the log gains `payments` {n, amount}.
- `apps/stock/services/purchase_edit.py`:
  - `update_purchase(..., bill_total)`: a header change (`changes.bill_total` [old, new] as strings);
  - excl. IVA purchase left without a bill total → ValidationFailed;
  - refresh after the write; a bill-total-only change is a real change (not `NothingChanged`).
- `apps/stock/selectors/purchases.py`:
  - `_HEADER` gains `number` and `pay_state`;
  - search gains `number__icontains`;
  - `PURCHASE_SHOWS` gains `due` (pay_state in unpaid/partial, not voided);
  - counts gain `due`.
  - New `pay_summary_with_cost(ids) -> {id: {total, payable, paid, due, over, methods}}`: lines total, bill_total, the payments sum and the distinct methods; at most 2 queries.
  - New `payments_with_cost(purchase_id)`: rows, voided included.
  - New `due_sum_with_cost()`: owner, one query: Σ(payable − paid) over due purchases.
  - `purchase_detail` gains `number`, `pay_state` (no `bill_total`: the with-cost summary carries it).
- `apps/portal/activity/labels.py`: labels for the two new actions.

**WP2 — portal (views, forms, templates, CSS, JS, i18n)**
- `apps/portal/stock/forms.py`:
  - `PurchaseHeaderForm` gains:
    - `bill_total` (MoneyField, optional) on new and edit;
    - on new only: `pay_mode` (full / part / later; radios; default full), `pay_method` (choices; default cash), `pay_amount` (MoneyField; required when part), `pay_ref` (≤ 80).
  - New `PaymentForm(StampedForm-like)` with `entry_key`, `paid_on`, `method`, `amount`, `reference`.
  - New `PaymentVoidForm` with `reason`.
- `apps/portal/stock/views_purchases.py`:
  - new, edit and void pass the new values;
  - list: rows gain `pay` (summary for seen rows), the Due chip and `due_sum` (owner);
  - detail: `payments`, `summary`, `can_pay`.
- New `apps/portal/stock/views_payments.py`:
  - `purchase_pay` (GET/POST `purchases/<id>/pay/`): 403 page outside the window; redirect with "Nothing is due" when due 0;
  - `payment_void` (GET/POST `purchases/<id>/payments/<pay_id>/void/`).
- `apps/portal/stock/urls.py`: two routes.
- `apps/portal/stock/texts.py`: history lines for the payment actions.
- Templates:
  - `templates/portal/purchases/form.html`: a Payment section; part fields shown with CSS `:has()`, no new JS;
  - `detail.html`: the number in the title and a payments section;
  - new `pay.html` and `payment_void.html`;
  - `list.html`: the Due chip;
  - `_rows.html`: the number, the payment cell and `is-due` / `is-over` row classes.
- `static/portal/stock.css`:
  - payment section, pills (due red, paid green, over amber);
  - `.s-row.is-due` tint plus a left stripe (light and dark);
  - Due chip tone.
- `locale/it|en` .po/.mo: the new strings (polib).

**WP3 — tests**
- `apps/stock/tests/test_purchase_payments.py`:
  - rules;
  - add: full / part / over / zero / replay / other user's key / window closed / voided purchase;
  - void payment: void twice, wrong purchase;
  - purchase void voids payments;
  - edit changes state (partial → paid, paid → overpaid);
  - excl. IVA needs a bill total;
  - triggers: UPDATE of amount refused, DELETE refused, un-void refused;
  - number: format, unique, backfill function.
- Selector tests:
  - the counts SQL and the list SQL contain no `unit_cost` / `bill_total` / `amount`;
  - `pay_summary_with_cost` query count ≤ 2;
  - `due_sum_with_cost`.
- `apps/portal/tests/test_purchase_pages.py`:
  - the form saves a part payment;
  - the list shows the number, the Due pill and the row class;
  - a staff member outside the window sees the "Due" mark but no amount (unique amount string);
  - pay page: 403 / redirect / 422 over due / double submit;
  - payment void page;
  - Due chip count;
  - the owner's due sum.
- e2e `tests/e2e/test_stock_ui.py`:
  - new purchase with a part payment → the list row is coloured with Due;
  - add payment → Paid, colour gone;
  - layout checks at 360 / 390 / 768 / 1280 on the new pages.

## Data / migrations
- One migration, `stock/0006`. It is additive. The backfill touches every Purchase row once: dev about tens of rows, VPS the same.
- Migrate dev (`nrgift_dev`) and e2e (`nrgift_e2e_run`) locally. The VPS migrates only at a deploy the owner approves.

## UI (pages, states)
- **List row, phone (360):**
  - date badge | supplier, then `ACQ-… · invoice`, then meta | right: total plus a pill;
  - pills: red "Due €20.00", green "Paid · Cash", amber "Overpaid €5.00";
  - staff outside D3 see "Due" / "Paid" with no amounts;
  - an untracked row shows nothing.
- **List row, ≥ 768:** the last column (header "Payment") has three lines: total, "Paid €80.00 · Cash", Due pill.
- **Row colour:** a due row gets a soft red tint and a 3 px red left stripe. Overpaid gets amber.
- **Form Payment section:**
  - a segmented control: Paid in full / Part / Not paid yet;
  - type select;
  - amount (Part only);
  - "Reference & bill total" in a `<details>`, open when rates are excl. IVA or on an error.
- **Detail:**
  - title `Purchase ACQ-…`;
  - a payment card: Total / Paid / Due (red) or Overpaid (amber);
  - payments list;
  - an *Add payment* button (when due > 0 and allowed);
  - a void link per live payment (when allowed).
- **Pay page:** amount pre-filled with the due, type, date (today), reference, Save.
- **Void payment page:** the payment shown, a reason, and Void.

## Risks
- **Double payment from a double tap.** Covered by the `entry_key` replay and the UNIQUE constraint.
- **Paying more than due in a race.** Covered by the purchase row lock and the amount ≤ due check under the lock. `update_purchase` takes the same lock.
- **pay_state drifting from the truth.** Every write path that changes lines, costs, the bill total or payments goes through a service that refreshes under the lock. A test walks each path.
- **S2 leaks.** No money column in public selectors (SQL test). Staff pages are tested with unique amount strings.
- **Old purchases all turning red.** Avoided by `untracked`.

## Verification
- Unit: `.venv/Scripts/python -m pytest apps/stock apps/portal -q -p no:randomly -p no:cacheprovider`, then the full suite.
- `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `manage.py makemigrations --check --dry-run`.
- e2e: the stock_ui file and spa_nav on the e2e server (the e2e DB migrated).
- UI: screenshots at 360 / 390 / 768 / 1280, light and dark, of the list, form, detail, pay and void-payment pages; Lighthouse mobile on `/portal/purchases/` and the pay page.

## Build notes (2026-12-20)
- Built as v1.1. Extra after the review round: `no-store, private` on the detail, pay, payment-void and purchase-void pages (security-auditor, low); the post-lock replay of `add_payment` now has a deterministic race test (both taps queued on the row lock, read from `pg_locks`); the bill total is asked before the part amount when rates exclude IVA; `purchase_list(show="due"|"voided")` needs neither author nor day (`selectors.show_condition`); `seed_demo_stock` passes a bill total; a voided purchase's card hides "Paid" (its payments are voided too).
- UI: the payable is labelled "Total" (IT "Totale"), not "To pay": "To pay" and "Due" are both "Da pagare" in Italian. On phones the summary is 3 boxes in a row (4 boxes: 2 x 2). The purchase number never breaks (`.s-pno` nowrap) and the detail title wraps instead of cutting the number. The payment void link says "Void payment" (msgid "Void" is "Annulla acquisto" in IT).
- List columns (owner, 2026-12-20: "I don't see the transaction no, payment type, amount and due on the list"): every payment value now has its own named place. From 768 px the table header reads Date | Transaction no · Supplier | (Items · Entered by, from 1280 px) | Payment type | Total | Paid | Due; the number is the row's first, bold line. On phones the card shows the number, supplier and "Total" at the top and a strip of three labelled cells under it: Payment type | Paid | Due. Due is a red pill (amount for viewers who may see money, "Due" for the others), "Paid" green, "Overpaid €x" amber, "Not tracked" grey text for purchases saved before plan-018, "Voided" grey. Viewers outside D3 get a dash in the type, total and paid cells. The cell labels stay for screen readers on the table (1 px clip).
- Selling price on the purchase form (owner, 2026-12-20: "the forms like the purchase page, with the sales price, updated on the item; adding an item brings its last purchase rate and sales rate"). Owner only (M5 for the price, S2 for the rate): each line has a "Sale €" input with the variant's current price and a hidden `sale_was[]` (the price the page showed). Adding a product types in the last rate of a lot in the form's IVA mode (`vat=1|0` travels from the find sheet; a rate of the other mode is only shown in the hint) and the current price. A changed price is checked before the purchase is saved (`pricing.check_sale_prices`: catalogue rules, 422 on the line, nothing saved) and set AFTER the purchase transaction (`pricing.apply_sale_prices`: one variant per short transaction, Variant lock only, never inside a stock transaction; already at the new price = skipped, so a replayed post is harmless; moved since the page = left alone and reported). The catalogue logs `price_changed`. An edit that changes only prices saves them without "Nothing changed.". Staff forms are unchanged (no sale input, no typed-in rate). The rate-up note leaves out products whose price was just set. Enter key: qty -> rate (selected) -> sale -> find sheet.
- Known, not built: a resubmit from Back with an EDITED amount reuses the entry key and answers "Already saved." (the replay does not compare amounts; with no-store the page now reloads with a fresh key in most browsers). R13 switch and supplier credits: owner.
- plan-020 changes to this plan (2026-12-22): **"Paid now" is removed** from the new-purchase form and from `receive_purchase` (no `payment=` / `PaymentInput`, no pay modes): a new purchase starts unpaid, and payments are made after saving, on the purchase page. If its supplier has credit, the credit is put on the new purchase by itself on save. **A purchase void now keeps the cash**: its payments are still voided with it, but the money stays as supplier credit (allocations go back to their supplier payment, single payments become "overpaid" credit headers). An edit that lowers the payable below what was paid converts the extra into supplier credit too (a purchase with no supplier still shows Overpaid). See plan-020 (AC10, AC11, AC13, v3 A, Review 3).
