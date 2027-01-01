# Plan 012 — Returns
Status: approved for build 2026-12-25 (owner: all defaults Q1-Q14), adversarial review 1 folded in (v1.1); slice A built 2026-12-25, slice B built 2027-01-01, slice C not started · Created: 2026-12-25 · Requirement: [docs/BRD/09-returns.md](../BRD/09-returns.md)

Builds on: plan-005/006 (ledger, gate, `start_refund`), plan-008 (portal orders), plan-021 (entry_key, void-only, lock order), plan-023 (Tax Free), plan-025 (report viewer). It touches orders, payments, refunds and stock, so it needs an **independent adversarial review (architect)** before it is final (CLAUDE.md §6).

Scout correction: the portal product form already has the "Can be returned" toggle (`apps/portal/catalogue/forms/products.py:139`). Q4 therefore needs only the data migration.

## Goal and acceptance criteria
- **AC1 Start.**
  - Staff or the owner create a return for a Delivered or Partially returned order: online orders and counter sales (Order page → New return, or Sales → Returns → New).
  - The customer requests one from My orders (slice B).
  - A return holds items and qty (≤ what is still returnable on each line), one reason (changed mind / damaged / wrong item / other) and a note.
  - Number: `RES-2026-000001` (its own sequence; plan-021 uses `RET-`).
- **AC2 Rules.**
  - The window is `ShopSettings.return_window_days` (default 30), counted from `delivered_at`.
  - Only lines whose product has `Product.returnable` can be returned.
  - Customers and staff are refused outside these rules. The owner may go outside them with an exception reason.
- **AC3 Flow.**
  - Requested → Approved (owner) → Received & checked (staff/owner) → Refunded (owner refund; Refunding while PayPal is still open).
  - Rejected (owner, with a reason) from Requested or Approved.
  - Closed = finished with no money back (owner, with a reason).
  - A return the owner creates starts as Approved.
- **AC4 Receive.**
  - Per line, staff set Back to stock (pre-filled with the asked qty) and Damaged. Units not received drop out of the return.
  - Back to stock: into the same FIFO lots, at the cost the sale took (`OrderLineLot`, `fifo.put_back`; `returned_qty` only grows).
  - Damaged: a `DamagedLot(source=return)` at that cost, "at risk" until write-off or repair (owner, existing pages, D5).
- **AC5 Amount.**
  - Per unit: `unit_price` minus that unit's coupon share (largest remainder in cents, fixed unit order). It is frozen at receive.
  - Shipping is suggested only when this return completes the whole order and its reason is damaged or wrong item.
  - The owner can change the total (down, or up to what the order still counts as due, which is what was paid) with a reason.
- **AC6 Refund.**
  - The money goes back by the same method, per payment row: PayPal captures through `start_refund(reason="return")` and the gate; cash, card and bank through the manual-refund core with code `return` (the owner pays out by hand).
  - Every refund is a refund row plus an OrderCredit, so the balance stays 0. Never more than was paid. Verified stays.
- **AC7 Order status.** When a return finishes (refunded, or closed after its goods came back), the order becomes Partially returned or Returned, counted from the units of all finished returns. A rejected return changes nothing.
- **AC8 Profit.** One `ReturnLineCost` row per line at finish. Owner profit (order page, Home) is net. Old cost rows are never edited.
- **AC9 Tax Free.**
  - A return never changes a Tax Free record. This **overrides** `docs/plan-023/plan.md:59` ("plan-012 must cancel the record"), following plan-023's own R1-2 principle that the record is a paper trail the owner corrects by hand; owner question Q14 (review 1 M5).
  - `_finish` calls `review_on_ledger_change` itself.
  - New ineligible code `returned`.
  - Expect two review events and alerts per return on a Tax Free sale: `below_min` from the ledger hook inside the refund tx, then `returned` from `_finish`.
- **AC10 Mails** (online orders with an email): request received, approved (with instructions), rejected (with the reason), refunded. One refund mail per return: the per-row refund mails are suppressed for return parts.
- **AC11 Roles.**
  - Staff create, receive and check, and see only prices paid.
  - The owner approves, rejects, refunds, adjusts and closes, and sees cost (only through `*_with_cost` / `owner_selectors`).
- **AC12 R17** Returns & damage report (owner) in the plan-025 viewer, with PDF and Excel.
- **AC13 Pages.** Portal: English, htmx boost, mobile first at 360/390/768/1280. Storefront: IT/EN.

## Approach (and rejected alternative)
- **Returns live in `apps/orders`.** Tables `CustomerReturn`, `CustomerReturnLine`, `ReturnRefund` (one refund part per payment row) and `ReturnLineCost` (owner only). `OrderLine` stays frozen.
- **Stock effects** go through a new stock primitive `customer_returns.take_back`. The orders service calls it under the Order and stock locks.
- **Money:**
  - The orders service plans the parts in one transaction and books the manual and credit parts there.
  - `apps/payments/services/return_refunds.py` then calls `start_refund` for each PayPal part, outside any transaction. orders never imports payments.
  - Each PayPal attempt carries `return_part_id`, written in `start_refund`'s tx 1.
  - An `on_ledger_changed` handler in payments settles the part when the gate has booked the verified refund. So the part and the return can reach Refunded only from a gate-verified PayPal refund (D0006).
- **Rejected: one return-wide refund with no parts**, followed by a plain money-panel refund. The link between money and goods would be lost (R17, profit reversal). A crash between the two would leave goods back and no refund. A mixed-method order (B deposit by PayPal plus cash) could not be split per row.
- **Rejected: a status-only flag on `OrderLine`.** The lines are frozen by trigger, and partial returns need a history.

## Data / migrations (all additive; no backfill, there are no returns yet)
### `orders/0012_returns`
- **Enums:**
  - `ReturnStatus`: requested, approved, rejected, received, refunding, refunded, closed.
  - `ReturnReason`: changed_mind, damaged, wrong_item, other (`SHOP_FAULT` = damaged, wrong_item).
  - `ReturnOrigin`: customer, portal.
- **`CustomerReturn`:**
  - `number` (20, unique): `db_default orders_return_next_number()` over sequence `orders_return_number_seq`, Europe/Rome year, copied from 0001.
  - `order` FK PROTECT `returns`; `status`, `origin`, `reason`.
  - `customer_note` (500) and `staff_note` (500): free text stays on the row.
  - `outside_window` bool, `non_returnable` bool, `exception_reason` (300).
  - `decision_reason` (300): the reject or close reason.
  - `entry_key` UUID, unique.
  - `created_by`, `created_at`; `approved_at/by`, `received_at/by`, `finished_at`, `decided_by`.
  - Owner-only money: `goods_value` Dec(10,2) null (set at receive), `shipping_refund` Dec default 0, `refund_total` Dec null (set at refund start), `adjust_reason` (300).
  - CHECKs:
    - the enums;
    - money 0 ≤ x < MAX;
    - (outside_window or non_returnable) ⇒ exception_reason not blank;
    - rejected/closed ⇒ decision_reason not blank;
    - received or later ⇒ goods_value set;
    - refunding/refunded ⇒ refund_total set.
  - Indexes:
    - (order, id);
    - (status, −created_at);
    - (−finished_at) WHERE finished_at IS NOT NULL;
    - partial UNIQUE (order) WHERE origin='customer' AND status IN (requested, approved): one open customer request per order;
    - partial UNIQUE (order) WHERE status='refunding': one return in refunding per order, so a pending part with no attempt cannot have its room taken by a second return (review 1 M1).
- **`CustomerReturnLine`:**
  - `customer_return` FK `lines`; `order_line` FK PROTECT `return_lines`; `variant` FK PROTECT (copied, D0007); `position`.
  - `qty` (1..999, asked).
  - `qty_restock`, `qty_damaged` (null until receive, ≥ 0, sum ≤ qty).
  - `first_unit` (null, ≥ 1); `value` Dec(10,2) null.
  - UNIQUE (customer_return, order_line); indexes (order_line), (variant).
- **`ReturnRefund`** (a refund part):
  - `customer_return` FK `refund_parts`; `kind` paypal / manual / credit.
  - `source_payment` FK Payment null PROTECT.
  - `amount` > 0; `status` pending / completed / failed / dropped.
  - `refund_payment` OneToOne Payment null; `credit` OneToOne OrderCredit null.
  - `drop_reason` (300); `created_at`, `finished_at`.
  - CHECKs:
    - kind=credit ⇔ source null;
    - completed ∧ kind≠credit ⇒ refund_payment set;
    - kind=credit ⇒ refund_payment null;
    - dropped ⇒ kind=paypal ∧ drop_reason not blank.
  - UNIQUE (customer_return, source_payment) WHERE source_payment IS NOT NULL (review 1 m3).
- **`ReturnLineCost`** (owner only, like `OrderLineCost`): `return_line` OneToOne, `cost_reversed` Dec(12,2), `value_weight` Dec(10,2) (the line's frozen `value`), `cost_mixed_vat`, `computed_at`.
  - Revenue is **not frozen** (review 1 B2b). Owner selectors and R17 compute it at read time: `revenue_reversed = max(0, min(goods_value, Σ completed parts − shipping_refund))`, split over the lines by `value_weight` with largest remainder (all weights 0 → the first line). A PayPal part that completes late is counted automatically, and a goodwill top-up above `goods_value` never reverses more revenue than the lines ever earned (m1).
- **Small changes:** `MoneyFormKey.Action += RETURN_REFUND`; the `OrderCredit` docstring says `ReturnRefund.credit`.
- **RunSQL** (each one with a reverse):
  1. `orders_customerreturn_guard`:
     - no DELETE;
     - frozen: number, order, origin, reason, entry_key, created_by/at and the exception fields;
     - status moves only along the graph below;
     - money columns are set once, by their own step;
     - `customer_note` and `staff_note` may only become '' (privacy erase, m8). The owner's reasons (`exception_reason`, `decision_reason`, `adjust_reason`) are business records and stay; their input boxes say "No personal data here".
  2. `orders_returnline_guard`:
     - INSERT only while the return is requested/approved, the order line belongs to the return's order, and the variant is the line's variant;
     - UPDATE only the four receive columns, NULL → value, once; `first_unit` may stay NULL when the line received 0 units (m4);
     - no DELETE.
  3. Deferred `orders_check_return_qty(order_line)`: Σ over non-rejected returns of COALESCE(restock+damaged, qty) ≤ `OrderLine.qty`.
  4. `orders_returnrefund_guard`:
     - INSERT only while the return is received (the service inserts every part **before** it updates the return's status in the same tx); the source is a payment row of the same order whose method matches the kind; an INSERT may already be `completed` with its links set (manual and credit parts) (m4);
     - identity and amount frozen;
     - status pending→completed|failed, failed→pending|completed|dropped, dropped→completed (PayPal completed late);
     - refund_payment and credit set once; refund_payment is kind=refund, has related_payment = source, and is on the same order;
     - no DELETE.
  5. `ReturnLineCost`: `orders_append_only` and no delete.
  6. Deferred `orders_check_return(id)`:
     - received or later ⇒ every line received and `goods_value` = Σ value;
     - refunding ⇒ at least one part;
     - refunded ⇒ no pending/failed part and at least one completed.
  7. Last: `RunPython(noop, refuse_if_rows)`.

### `stock/0013_customer_returns` (depends on orders 0012)
- `MovementKind`: `CUSTOMER_RETURN="customer_return"` and `RETURN_DAMAGED="return_damaged"`.
- `StockMovement.customer_return_line`: string FK `orders.CustomerReturnLine`, null, PROTECT.
- `stk_move_shape` is rewritten:
  - every existing shape also requires `customer_return_line` null (in `_shape` and the two plan-021 branches);
  - `customer_return`: on_hand_delta > 0, damaged 0, with lot + order_line + customer_return_line; no other links;
  - `return_damaged`: on_hand 0, damaged_delta > 0, with lot + damaged_lot + order_line + customer_return_line; no other links.
- RunSQL:
  - a deferred constraint trigger `stock_check_line_lot_returns`, fired on `OrderLineLot` UPDATE **and** on `stock_stockmovement` INSERT WHEN kind IN ('customer_return','return_damaged') (review 1 M7): `returned_qty` = Σ(customer_return on_hand + return_damaged damaged) for that (order_line, lot), so a movement without its `returned_qty` bump is refused too;
  - a BEFORE INSERT guard on the two kinds: the return line's order_line and variant equal the movement's.
- `checks.py`: `check_customer_returns`. Each `DamagedLot(source=return)` has exactly one return_damaged movement of `qty_in`; `returned_qty` matches the movements.
- Old rows pass, because the new FK is null.

### `payments/0003_refundattempt_return_part` (depends on orders 0012)
- `RefundAttempt.return_part`: FK `orders.ReturnRefund`, null, PROTECT, `refund_attempts`.
- CHECK `(reason='return') = (return_part IS NOT NULL)`. The migration refuses if an old `return` attempt exists (none can: the portal never offered it).
- Partial UNIQUE (return_part) WHERE status IN ('pending','unknown'): one live attempt per part. `completed` is **not** in the index (review 1 B1): the gate books a COMPLETED refund even on a `failed`/`unknown` attempt (`apps/payments/services/gate.py:510-513`), so a released attempt that completes after a "Send again" already completed must still be written. A second completed attempt on a part is flagged, never refused (see `sync_return_parts`).

### `shop/0008_return_window`
- `return_window_days` PositiveSmallInteger, default 30, CHECK 1..365.
- It sits on the Payments settings page (`PaymentsInput`, `_clean_payments`, `payments_updated_at`) with a history label.

### `catalogue/0003_perishables_not_returnable`
- RunPython sets `returnable=False` for products in the categories with slugs fiori, pasticceria and gastronomia; the reverse is a noop.
- No schema change. It does overwrite a True the owner may have set on those products; the count is logged and the release note says so.
- Personalised items are unticked by the owner on the product form. No category flag (not needed).

## State machine
| Return from → to | Who | When |
|---|---|---|
| — → requested | customer (B), staff | create |
| — → approved | owner | the owner creates it |
| requested → approved | owner | approve (mail with instructions) |
| requested, approved → rejected | owner | reason; nothing moves (mail) |
| approved → received | staff, owner | receive & check: stock moves, values frozen |
| received → refunding | owner | refund with ≥ 1 PayPal part |
| received → refunded | owner | refund with manual / credit parts only |
| refunding → refunded | system | the last PayPal part completed (gate → sync), or failed parts dropped with ≥ 1 completed |
| received → closed / refunding → closed | owner | close without refund / every part dropped |

**Order** (`apps/orders/transitions.py`):
- Rules, all with actor `system`:
  - DELIVERED → PARTIALLY_RETURNED (guard `returns_some`);
  - DELIVERED → RETURNED (`returns_all`);
  - PARTIALLY_RETURNED → RETURNED (`returns_all`).
- They are applied only by `_finish`. Units = Σ(restock+damaged) of lines in refunded or closed returns, against Σ `OrderLine.qty`.
- `Rule` gains `channels: frozenset[str] = frozenset({"online"})` (m9; update the module docstring at `transitions.py:4-7`). The three rules allow online and store, because today `assert_transition` refuses every store order.
- "This return completes the whole order" (shipping suggestion, AC5) means: after this return is received, Σ(restock+damaged) over all non-rejected returns of the order = Σ `OrderLine.qty` (m11).
- Events `partially_returned` / `returned`. FINAL/DONE in `tokens.py` already fit.

**Readers of these statuses:**
- `portal_selectors._SOLD` (Home "sales today"): unchanged. A fully returned sale drops out; a partial one stays gross. Net figures are plan-014.
- `public_selectors.SOLD_STATUSES` (ranking): unchanged.
- `privacy.py:89`:
  - drop `RETURNED and paid > 0` (a changed-mind return keeps the shipping, which would block erasure forever);
  - add blocker `open_return` while any return is not final. It must also be added to `apps/accounts/privacy_services.py` `BLOCKER_CODES` (the orders section returns only codes listed there, `privacy.py:108`) and to `apps/storefront/views/account_privacy.py` `BLOCKER_TEXT` with an IT text (review 1 M3);
  - the `return_window` blocker waits `max(ERASURE_WAIT_DAYS, return_window_days)` days (`privacy_services.py:22` is hard-coded 30; the window can be up to 365);
  - the export lists the subject's returns; the erase blanks `customer_note` and `staff_note`.
- `apps/fulfilment/privacy.py:37` (`label_open`): use `DONE_STATUSES` instead of `FINAL_STATUSES`, otherwise a Partially returned order with a Sendcloud shipment blocks erasure forever (review 1 M4).
- `apps/orders/services/maintenance.py` `FINAL_STAMPS`: add `"partially_returned": "delivered_at"` and `"returned": "delivered_at"`, so the V20 IP/session hashes are still blanked after a return (M4).
- `apps/fulfilment/selectors.py:54` (customer tracking): unchanged. Tracking hides once an order is Partially returned / Returned; the parcel was delivered and the Returns card takes over.
- `apps/orders/services/linking.py:49` (Verified at link time): grant for DELIVERED **and** PARTIALLY_RETURNED (goods kept, real money paid); not for RETURNED.
- `review.py:98` (Verified basis): unchanged. A return never fires `on_reversal`.
- `tax_free.ineligible_code`: new check `returned` (Partially returned / Returned) placed **after** `not_store` (m10), with an IT text.
- `payments/services/sweep.DELIVERED_STATES`: add RETURNED, so captures of a returned order are still checked for chargebacks.

## Services
**Lock order** (all return writers; extends `orders/services/_common.py` and `stock/services/locks.py`):
1. Order (`lock_order`);
2. the CustomerReturn row;
3. its lines;
4. its ReturnRefund parts;
5. the order's Payment rows;
6. RefundAttempt rows;
7. VariantStock (`stock_for(order)`, ONE call);
8. StockLot (variant, received_on, id);
9. OrderLineLot (id);
10. DamagedLot (inserts only).

The customer profile is never locked. `start_refund` takes 2/4 (claim) right after the Order lock and before 5/6. The gate path (`record_refund` → hook → sync) takes 2/4 after 6. That is safe because every writer of these rows holds the Order lock first. `fresh_actor` runs after the Order lock, and `forbid_own_order` on every portal write.

**Errors** (`apps/orders/errors.py`):
- existing: PermissionDeniedError 403, ValidationFailed 422 (field keys), TransitionRefused 409, StaleOrder 409, PaymentInFlight 409, PaymentRefused 409;
- new: `DuplicateEntry(OrderError)` 409 (an entry_key of another user or order) and `ReturnNotFound(OrderError)` 404 (customer side).
- All texts are `gettext_noop` with IT entries.

### `apps/orders/services/returns.py` (slice A)
- **`create_return(*, actor, entry_key, order_id, lines: list[LineAsk], reason, note="", exception_reason="") -> tuple[CustomerReturn, bool]`.**
  - Before the transaction: clean the texts; 1..50 lines.
  - In the transaction:
    1. lock_order → fresh_actor → forbid_own_order;
    2. `_replay` (same user + order → (ret, False); else DuplicateEntry);
    3. the order is Delivered or Partially returned;
    4. qty ≤ `units_left` (`ValidationFailed{"lines.i.qty"}`);
    5. window or non-returnable: staff get TransitionRefused ("Only the owner can…"); the owner must give `exception_reason`;
    6. savepoint insert (an entry_key race → replay);
    7. status `approved` for the owner, `requested` for staff;
    8. event `return_requested {return_id, number, origin}` (plus `return_approved` for the owner), log, `alert_owners` ("Return to approve"), a Tax Free warning flag in the result.
- **`approve_return(return_id, *, actor, expected_status)`** and **`reject_return(..., reason, expected_status)`:** owner only. A repeat of a step that is already done returns the row and writes nothing.

### `apps/orders/services/returns_receive.py`
- **`receive_return(return_id, *, actor, counts: dict[int, tuple[int, int]], note="", expected_status="approved") -> CustomerReturn`** (staff and owner):
  1. lock_order → return → fresh_actor → forbid. If already received, a quiet no-op.
  2. Lines FOR UPDATE. Each line needs 0 ≤ restock, damaged and restock+damaged ≤ qty; the total must be ≥ 1, otherwise "Nothing was received: reject it instead".
  3. `first_unit` = units already received on that order line in other returns + 1. `value` = Σ `pricing.unit_values(...)` over those units.
  4. `stock_for(locked)`, then `customer_returns.take_back(...)` with `batch=uuid5(entry_key, "receive")`.
  5. Save the line columns, `goods_value`, `received_at/by` and `staff_note`; status received.
  6. Event `return_received {return_id, back, damaged}`, log, `alert_owners` ("ready to refund").
- A voided lot (`LockedError` from `put_back`) becomes TransitionRefused "That stock batch was voided: mark it damaged."
- A `ShortStockError` from `take_back` (room re-check failed) becomes StaleOrder "This changed meanwhile: open it again." (m5); no stock exception reaches a view.
- **`apps/orders/pricing.py`:**
  - `unit_values(unit_price, qty, coupon_share) -> list[Decimal]`: the extra cents go on the first units, Σ = line net;
  - `units_value(line, first_unit, n)`.
  - Repeated partial returns can never refund more than the line paid.

### `apps/stock/services/customer_returns.py`
- **`take_back(stocks, parts: Sequence[BackPart], *, user, batch, note="") -> list[BackLot]`.**
  - Types:
    - `BackPart(order_line_id, return_line_id, variant_id, restock, damaged)`;
    - `BackLot(order_line_id, return_line_id, lot_id, outcome, qty, unit_cost, cost_includes_vat, damaged_lot_id)`.
  - The caller holds the Order lock and `lock_stock` for every variant.
  - Steps:
    1. Plan over the line's `OrderLineLot` rows (room = qty − returned_qty) in id order, restock units first, then damaged.
    2. Lock all StockLots in one query (variant, received_on, id).
    3. `OrderLineLot` FOR UPDATE and re-check the room (ShortStockError).
    4. Restock: `fifo.put_back`, `returned_qty += n` (F update), and a `customer_return` movement.
    5. Damaged: `DamagedLot(source=RETURN, lot, unit_cost=OrderLineLot.unit_cost, cost_includes_vat=lot's)`, `damaged += n`, `returned_qty += n`, and a `return_damaged` movement.
    6. Log `stock.customer_return` (ids and quantities only).
  - Staff may run it: it records cost but never shows it.
- `movements.record(..., customer_return_line_id=None)`.

### `apps/orders/services/returns_refund.py`
- **`start_return_refund(return_id, *, actor, total, shipping: bool, adjust_reason, allocations: dict[int, Decimal], note, expected_paid, expected_goods_value, form_key, paypal_left: Callable[[Payment], Decimal]) -> RefundPlan(ret, paypal_parts)`** (owner):
  1. lock_order → return → fresh_actor(owner) → forbid. A status of refunding or refunded gives StaleOrder("This was already done.").
  2. `check_expected(paid, goods_value)` → `use_form_key(RETURN_REFUND)` → no payment in flight.
  3. b = balance. If `b.balance < 0`: PaymentRefused "The order is overpaid: fix it in the money panel first."
  4. Suggested = goods_value + (shipping_fee if shipping is allowed and chosen). A total that differs needs `adjust_reason`. 0 < total ≤ `b.amount_due`.
  5. `credit_only = min(total, b.balance)`; `money = total − credit_only`.
  6. Lock the Payment rows. Each allocation must be a payment row of this order, within its room (non-PayPal `_row_left`, PayPal `paypal_left`), and Σ = money (`ValidationFailed{"alloc"}`).
  7. Write the parts:
     - the credit part: `OrderCredit(reason="return")`, completed;
     - manual parts: `ledger.book_manual_refund(locked, row, amt, text=f"Return {number}", reason_code="return", who=..., credit_reason="return", mail=False)`, completed;
     - PayPal parts: pending.
  8. Save refund_total, shipping_refund and adjust_reason. Status refunding, or `_finish` when there is no PayPal part. Event `return_refund_started`, log.
- **`claim_paypal_part(locked_order, part_id, *, capture_id, amount)`:** called inside `start_refund` tx 1. The part must be of a refunding return, kind paypal, with source = capture, an equal amount, and status pending or failed (it moves to pending). A part that already has a live attempt (pending/unknown) gives PaymentInFlight, never an IntegrityError (m2). Otherwise PaymentRefused.
- **`settle_paypal_part(locked_order, part_id, *, refund_payment_id, credit_id)`** and **`fail_paypal_part(locked_order, part_id)`:** called by the sync under the held Order lock. When no part is pending or failed any more, `_finish` runs.
  - **On a final return** (refunded or closed; a COMPLETED that arrives after a Drop): settle only links the part (completed, `refund_payment`, `credit`), writes the event `return_refund_late` and alerts the owners. It changes no return status and writes no cost row (review 1 B2a). Revenue is read live (see `ReturnLineCost`), so profit and R17 count it.
- **`mark_not_sent(locked_order, part_id)`:** a part whose `start_refund` call raised before any attempt was written moves pending → failed in a short tx under the Order lock, so Send again and Drop both work (review 1 M1).
- **`drop_paypal_part(part_id, *, actor, reason, expected_status="failed")`** (owner): failed → dropped. When nothing is open, `_finish`: refunded if anything completed, else closed.
- **`close_return(return_id, *, actor, reason, expected_status="received")`** (owner): received → closed, then `_finish`.
- **`_finish(locked, ret, who)`:**
  1. Status and `finished_at`.
  2. `ReturnLineCost` per line: cost = the return's movements × `OrderLineLot.unit_cost`; `value_weight` = the line's value. Revenue is computed at read time (see Data), never stored. `_finish` runs once per return: a second call on a final return is a no-op.
  3. The order transition (SYSTEM), when its guard fits.
  4. `tax_free.review_on_ledger_change(locked)`.
  5. Event `return_refunded` / `return_closed {return_id, amount}`, log.
- **`ledger.py`:**
  - `record_manual_refund` keeps its signature and guards. Its write moves into `book_manual_refund(locked, row, value, *, text, reason_code, who, credit_reason="refund", mail=True) -> tuple[Payment, OrderCredit | None]`. The core itself keeps `_check_row`, the paid cap and the in-flight check (`ledger.py:411-419`), so no caller can skip them (m6).
  - `RefundCode.RETURN` is accepted only by the core: `allowed_refund_codes` never yields it, so the money panel cannot use it.

### `apps/payments/services/return_refunds.py`
- **`refund_return(return_id, *, actor, data: ReturnRefundInput) -> ReturnRefundOutcome(completed, pending, failed, not_sent)`:**
  - Raises RuntimeError when `connection.in_atomic_block`.
  - Runs `start_return_refund(..., paypal_left=refunds.refundable)`, which commits.
  - Then, with no transaction open, for each PayPal part: `refunds.start_refund(order, part.source_payment_id, part.amount, RefundReason.RETURN, actor=actor, note=note or f"NR Gift Shop return {number}", return_part_id=part.pk)`.
  - An OrderError on one part is logged (class name only) and counted `not_sent`; that part moves to failed (`mark_not_sent`) and shows "Send again" and "Drop".
- **`retry_return_part(part_id, *, actor) -> RefundAttempt`:** the same call, for a pending part with no live attempt or a failed part.
- **`sync_return_parts(order)`:**
  - An `on_ledger_changed` handler, registered in `PaymentsConfig.ready`. It exits after one `EXISTS` query when the order has no return in refunding and no PayPal part that is not completed (m16).
  - **It never raises into the gate** (review 1 B2c): it runs in a savepoint, first runs `SET CONSTRAINTS <the orders return triggers> IMMEDIATE` so a deferred return check fails inside the savepoint, and on any exception logs the class name, alerts the owners ("Return refund needs a look") and returns. The gate's ledger rows are kept.
  - **Decides per part from all its attempts** (review 1 M2): any completed → settle with the oldest completed one; else any pending or unknown → leave the part pending; else → failed.
  - A second completed attempt on an already completed part (B1 sequence) leaves the part alone, calls `flag_review(order, "return_double_refund")` and alerts the owners. The gate still writes that row and its credit.
  - Idempotent.
- **Tick `resync_return_parts`** (in the existing reconcile schedule): settles any part whose attempt is completed but whose part is not (a sync that failed), alerts the owners on parts pending > 15 minutes with no live attempt (M1), and on returns approved > 30 days without receive (m12; the owner can reject them).
- **`refunds.start_refund`** gets `return_part_id: int | None = None`:
  - it is required with reason `return` (else ValidationFailed) and refused with any other reason;
  - `claim_paypal_part` runs right after `lock_order`/`fresh_actor`;
  - the attempt stores the part.
  - Every other caller is unchanged.
- **`payments/emails.on_event`** skips `order_refunded` for a row whose attempt has a `return_part`.

### `apps/orders/services/returns_customer.py` (slice B)
- **`request_return(*, customer, order_id, entry_key, lines, reason, note) -> tuple[CustomerReturn, bool]`.**
  - The `cancel_request.py` pattern:
    1. lock_order;
    2. an active customer who owns the order, the order is online and Delivered or Partially returned (else ReturnNotFound / TransitionRefused);
    3. window and returnable checked strictly;
    4. one open customer request per order;
    5. replay by entry_key;
    6. insert, status requested, origin customer;
    7. event `return_requested {return_id, number, has_note}`;
    8. `alert_portal_users`.
  - The view checks the rate limit: 5 per hour.

### Mails (`apps/orders/emails.on_event`, online orders only)
- New branches: `return_requested` (only when the origin is customer), `return_approved`, `return_rejected` and `return_refunded`.
- New templates `templates/notify/order_return_{requested,approved,rejected,refunded}/` (subject, txt, html).
- The context is read from the row: RES number, items, the shop address from settings (approved), the reject reason, and the money refunded (PayPal / in shop). A refund that is only a credit (no money moved) gets its own wording ("Your return is complete; nothing more was due back") instead of "refunded €x" (m7).
- A return closed or rejected because the customer withdrew it still sends the "rejected" mail in v1; a separate `withdrawn` exit is a follow-up (`.x/.ai-suggest-me/`).
- Dedupe key `order-{id}-return-{rid}-{kind}`.

## Selectors
- **`apps/orders/return_selectors.py`** (no cost):
  - `return_list(status_key, q, page)`: one query plus the pager;
  - `return_page(number, *, owner)`: parts and refund total only when `owner=True`;
  - `units_left(order)`, `returnable_lines(order, *, now)`, `window_end(order)`;
  - `order_returns(order_id)` and `can_start_return(order)`;
  - `refund_suggestion(ret)` (goods value, shipping allowed, max total, credit_only);
  - `customer_returns(order_id)`.
- **`apps/payments/selectors.py`:** `return_refund_rows(order_id)` (room per payment row, PayPal via `refundable`) and `propose(rows, money)`: PayPal oldest first, then bank, card, cash.
- **`apps/orders/owner_selectors.py`:**
  - new `return_costs_with_cost(return_id)` (cost back to stock, cost at risk, ReturnLineCost);
  - `owner_costs` adds `returns` and `profit_net`;
  - `profit_between` adds Σ(cost_reversed − revenue_reversed) of returns finished in the window.
- **`apps/orders/return_report_selectors.py`** (C, owner only): `returns_report_with_cost(start, end)`. Blocks: summary, by reason, by variant, damaged from returns (at risk, written off, repaired, loss at cost), and the list of returns. One aggregate query per block.
  - Return rate (BRD 09 §6, m11) = units in returns finished in the period ÷ units sold in orders delivered in the period; shown per variant only when it sold ≥ 5 units in the period.

## Work packages (no file in two packages of the same stage)
**Slice A, portal end to end** (order: A1 → A2 ∥ A3a → A3b → A4 → A5a → A5b)
- **A1 data:**
  - models and migrations: `apps/orders/models.py`, `orders/migrations/0012_returns.py`, `apps/stock/models.py`, `stock/migrations/0013_customer_returns.py`, `apps/stock/checks.py`, `apps/payments/models.py`, `payments/migrations/0003_refundattempt_return_part.py`, `apps/shop/models.py`, `shop/migrations/0008_return_window.py`, `catalogue/migrations/0003_perishables_not_returnable.py`;
  - tests: `apps/orders/tests/test_return_guards.py`, `apps/stock/tests/test_customer_return_guards.py`, `apps/payments/tests/test_refund_return_part.py`, `apps/catalogue/tests/test_perishables_migration.py`;
  - existing test that breaks: `apps/stock/tests/test_reservation_guards.py:157` (a raw `returned_qty = 1` with no movement now fails the deferred check at teardown) — rewrite it to insert the matching movement (review 1 M9).
- **A2 stock:**
  - `apps/stock/services/customer_returns.py`, `services/movements.py`;
  - tests: `apps/stock/tests/test_customer_returns.py`.
- **A3a orders, create and decide:**
  - `services/returns.py`, `services/_returns_common.py` (lock_return, events, log), `return_selectors.py`, `errors.py`, `emails.py`, `selectors.py` (CUSTOMER_EVENTS += return_* and the two status events);
  - `templates/notify/order_return_{approved,rejected,refunded}/`;
  - `locale/it/LC_MESSAGES/django.po`: A3a's own msgids, so `test_i18n.py` stays green between A3a and A3b (m15);
  - tests: `apps/orders/tests/test_returns_create.py`, `test_returns_decide.py`, `test_return_mails.py`.
- **A3b orders, receive, refund and status:**
  - `services/returns_receive.py`, `services/returns_refund.py`, `pricing.py`, `services/ledger.py`, `transitions.py`, `services/tax_free.py`, `privacy.py`, `owner_selectors.py`;
  - `apps/shop/services/settings.py`; `locale/it/LC_MESSAGES/django.po` (the rest of slice A's orders msgids);
  - readers and privacy (review 1 M3, M4): `apps/accounts/privacy_services.py` (`open_return`, wait days), `apps/storefront/views/account_privacy.py` (`BLOCKER_TEXT`), `apps/fulfilment/privacy.py`, `apps/orders/services/maintenance.py`, `apps/orders/services/linking.py`;
  - lock-order docstrings: `apps/orders/services/_common.py:3-6`, `apps/stock/services/locks.py:1-11` (m14);
  - tests: `test_returns_pricing.py`, `test_returns_receive.py`, `test_returns_refund.py`, `test_returns_races.py`, `test_return_status_readers.py` (incl. `label_open` on Partially returned, `FINAL_STAMPS`, link-time Verified, `open_return` text);
  - existing test that breaks: `apps/orders/tests/test_transitions.py:48-53, :64` (asserts no store rules and no rule to `returned`) — update it (M9).
- **A4 payments:**
  - `services/refunds.py`, `services/return_refunds.py`, `apps.py`, `emails.py`, `selectors.py`, `services/sweep.py`, `services/reconcile.py` (the `resync_return_parts` tick);
  - tests: `apps/payments/tests/test_return_refunds.py`, including the B1 sequence (unknown → released → Send again completed → the first attempt completes late: booked, part unchanged, flagged), the B2 sequence (Drop → late COMPLETED: booked, part linked, no status change), a sync that raises (gate rows kept), and per-part attempt rules (M2).
- **A5a portal pages:**
  - new package `apps/portal/returns/`: `__init__`, `urls.py` (with stub views for A5b), `views.py` (list, detail), `views_new.py` (new + lines fragment), `views_steps.py` (approve, reject, receive, close), `forms.py`, `present.py`, `texts.py`;
  - shared files: `apps/portal/urls.py`, `converters.py` (`return_number`), `menu.py` (`returns` gets `path="/portal/returns/"`), `activity/labels.py`, `orders/views.py`, `orders/present.py`, `orders/texts.py` (event labels), `shopsettings/{forms,views,history}.py`;
  - templates: `templates/portal/returns/{list,new,_order_lines,detail,_lines,receive,reason}.html`, `templates/portal/orders/_returns.html`, `templates/portal/orders/_head.html` (New return), `templates/portal/shopsettings/payments.html`, `templates/portal/base.html` (loads the css/js);
  - static: `static/portal/css/returns.css`, `static/portal/js/returns.js` (init on `htmx:load`: receive caps, refund sum);
  - tests: `apps/portal/tests/test_returns_pages.py`, `test_placeholder_routes.py`, `test_spa_shell.py`;
  - e2e: `tests/e2e/test_returns_ui.py`, plus the new pages in `tests/e2e/test_spa_nav.py` and `tests/e2e/test_mobile_layout.py` (m14).
- **A5b refund pages:**
  - `apps/portal/returns/views_refund.py` (refund, retry, drop; owner, `reauthentication_required`), `apps/portal/payments/views.py` (the "return" code label);
  - templates: `templates/portal/returns/{refund,_parts}.html`;
  - tests: `apps/portal/tests/test_returns_refund_pages.py`.

**Slice B, customer request** (after A ships; B1 ∥ B2)
- **B1:**
  - `apps/orders/services/returns_customer.py`, `customer_selectors.py` (`can_request_return`), `emails.py` (the `return_requested` branch), `templates/notify/order_return_requested/`;
  - tests: `apps/orders/tests/test_returns_customer.py`.
- **B2:**
  - `apps/storefront/views/account_returns.py`, `forms_returns.py`, `urls.py`, `views/tracking.py` (labels, context);
  - templates: `templates/storefront/orders/{return_request,_returns}.html`, `tracking.html`;
  - `locale/it/LC_MESSAGES/django.po` (B1's msgids too, storefront strings, the URL);
  - tests: `apps/storefront/tests/test_return_request.py`;
  - e2e: `tests/e2e/test_return_request_ui.py`.

**Slice C, R17** (after A; C1 → C2)
- **C1:** `apps/orders/return_report_selectors.py`; tests `apps/orders/tests/test_returns_report_selectors.py`.
- **C2:**
  - `apps/portal/returns/report.py` (`data(owner)`, `sheet()`), `views_report.py`, `urls.py`, `menu.py` (Reports > "Returns & damage", OWNER_ONLY);
  - templates: `templates/portal/returns/report.html` (viewer, `report_tools` from/to), `templates/portal/reports/docs/returns.html`;
  - tests: `apps/portal/tests/test_returns_report.py`; e2e `tests/e2e/test_reports_ui.py`.

## URL contract
- Portal names are `portal:*`; every response goes through `protect()` (no-store).
- Anonymous → 302 to login, a customer → 403, staff on an owner route → 403, unknown → 404.

| Name | Method | Path | Role | Request → response |
|---|---|---|---|---|
| return_list | GET | `/portal/returns/?status=open\|approve\|receive\|refund\|done\|all&q=&page=` | staff, owner | 200 |
| return_new | GET/POST | `/portal/returns/new/?order=NR-…` | staff, owner | POST `entry_key, order, qty_<line_id>…, reason, note, exception_reason` → 303 detail ("Already saved" on a replay); 422; 409 (window / not returnable / duplicate / status) |
| return_order_lines | GET | `/portal/returns/new/lines/?order=` | staff, owner | fragment 200 (a "no delivered order" message inside) |
| return_detail | GET | `/portal/returns/<RES-…>/` | staff, owner | 200 (money and cost blocks for the owner only) |
| return_approve | POST | `…/approve/` | owner | `expected_status` → 303; 409 |
| return_reject / return_close | GET/POST | `…/reject/`, `…/close/` | owner | `reason, expected_status` → 303; 422; 409 |
| return_receive | GET/POST | `…/receive/` | staff, owner | `restock_<id>, damaged_<id>, note, expected_status` → 303; 422; 409 |
| return_refund | GET/POST | `…/refund/` | owner + reauth | `form_key, expected_paid, expected_goods_value, total, shipping, adjust_reason, alloc_<payment_id>, note` → 303 with completed / sent / not-sent message; 422; 409 stale or in flight |
| return_part_retry | POST | `…/parts/<id>/retry/` | owner + reauth | → 303; 409 |
| return_part_drop | GET/POST | `…/parts/<id>/drop/` | owner + reauth | `reason` → 303; 422; 409 |
| returns_report (+`_doc`, `_pdf`, `_xlsx`) | GET | `/portal/reports/returns/`, `…/doc/`, `/portal/reports/returns.pdf`, `.xlsx` `?from=&to=` | owner | D0013 headers; PDF 503 page; `returns-YYYYMMDD-YYYYMMDD.*` |
| storefront `order_return_request` | GET/POST | `/<lang>/order/<n>/return/` (IT `ordine/<n>/reso/`) | customer, own order | `entry_key, qty_<line_id>, reason, note` → 303 to the order page; 422; 409; 404 for a foreign order; 429 rate limit |

## UI (phone first, 360 px)
- **Returns list.**
  - Header "Returns" + "New return" (44 px). A scrollable chip row (Open · To approve · To receive · To refund · Done · All) and a search box (16 px) for RES or order number.
  - Cards: RES (bold) + status pill / order no. · date / "3 pcs · Damaged"; the owner also sees the refunded €. The whole card is a link.
  - 768+: a table (RES, Date, Order, Items, Reason, Status, Refund for the owner).
  - States: empty "No returns yet" / "No returns match" + Clear; the pager.
- **New return.**
  - The order number input + Find (htmx, `hx-disinherit`, `hx-sync`). The order block shows the delivered date and "Return window ends dd/mm/yyyy", or a warning "Outside the 30-day window": staff see "Only the owner can do this"; the owner gets the exception reason box.
  - Line cards: name / option, SKU, "Paid €12.50 each", "Can return: 2", and a stepper 0..max (44 px). Non-returnable lines show a pill and are disabled for staff.
  - Reason as 4 large radio rows; note; a Tax Free warning when the sale has a live record; Save in a sticky bottom bar.
  - 768+: two columns (lines | reason and note).
  - States: loading indicator; "No delivered order with this number"; "Everything is already returned"; 422 inline; success → detail.
- **Detail.**
  - Header: ←, RES, status pill; under it "Order NR-… · Online · 3 pcs". A compact progress Requested → Approved → Received → Refunded that wraps at 360.
  - Cards: Items (asked, back to stock / damaged chips, paid each, value); Notes (customer, staff); owner only: Refund parts (method · ref · € · pill Pending / Done / Failed / Dropped, with Send again and Drop) and Cost (back to stock, at risk); Timeline.
  - A sticky action bar (1–2 buttons of 44 px) for the role and status; staff on Requested see "Waiting for the owner".
  - 768+: two columns, actions in the header.
- **Receive.** One card per line ("Asked 2") with two steppers side by side, "Back to stock" (= asked) and "Damaged" (0), and a live "Not received: n"; a note; Save. 768+: table rows.
- **Refund (owner).**
  - Goods value (n pcs); a "Refund shipping €4.90" checkbox (only when eligible, pre-checked); Refund total (16 px, `inputmode=decimal`); a reason box that becomes required when the total changes.
  - "Paid €x · Still due €y".
  - Allocation rows (method, ref, "can refund €z", amount) pre-filled by `propose`, with a live "Allocated €a of €b" warning.
  - Note to the PayPal payer; Refund (sticky) with "Cash / card / bank: pay the customer by hand."
  - 768+: two columns.
  - States: 422 inline; 409 → detail with a message.
- **Reason page** (reject, close, drop): one textarea and the button. On reject: "The customer will read this."
- **Gated money pages (D0011:65, review 1 M6).** `refund.html` and the drop page (and the retry form) set `{% block shell %}` to `portal-plain`, without `hx-boost`, like `orders/owner_action.html` and `payments/order.html`. Every link or button into them (detail action bar, Refund, Send again, Drop) carries `hx-boost="false"`. The `returns.js` refund-sum code also starts on a normal page load (`DOMContentLoaded`), not only on `htmx:load`.
- **Order detail:** a Returns card (RES, status, pcs) and "New return" when `can_start_return`.
- **Storefront request (IT/EN).**
  - "Request a return"; "You can return items until …"; line rows with a stepper; non-returnable lines grey ("Not returnable"); reason radios; "Describe the problem" (no photos); Submit (sticky).
  - 768+: a centred 640 px card.
  - The order page gets a "Request return" button and a Returns card with customer wording: Requested / Approved – send the parcel with RES-… / Received / Refunded €x / Not accepted + reason.
- **R17 viewer.** From/To in two columns; the frame shows summary tiles, by reason, by product/variant, damaged from returns, and the list, as stacked cards inside a 328 px frame; the PDF / Excel / Print bar (plan-025).

## Security
- **Roles.**
  - `require_role` on every view; owner money steps sit behind `reauthentication_required` plus a `MoneyFormKey`.
  - Services re-check under the lock (`fresh_actor`, `forbid_own_order`).
  - On the customer side, a foreign order and a missing one get the same 404.
- **Money.**
  - The server recomputes values and caps (paid, row room, `amount_due`).
  - PayPal money only through `start_refund` → gate; Refunded only after a verified COMPLETED refund (D0006).
  - The money panel can never use `return`.
- **Cost.** Staff templates get selectors without cost. Owner blocks come only from `owner_selectors` / `*_with_cost`. R17 is owner only (staff get 403 on all 4 endpoints).
- **PII.**
  - Events and logs hold ids, numbers, counts and reason codes, never notes.
  - Notes are autoescaped; Excel text goes through the formula guard.
  - The privacy export lists returns; the erase blanks `customer_note`.
- **Abuse.** entry_key replay; one open customer request per order; 5 requests per hour; CSRF.

## Risks
- **PayPal refused or unknown.** The part stays pending/failed and the owner gets the existing alerts.
  - Exits: Send again, or Drop (a PayPal-only order with a PayPal refusal, e.g. a dispute, cannot be refunded by hand through the ledger).
  - A PayPal refund completed after a Drop is still booked by the gate (flag `refund_after_failed`); the part is only linked (completed), the return keeps its final status, the event `return_refund_late` is written and the owner reviews it. Profit and R17 count it because revenue is read live.
  - A second PayPal refund for the same part (a released `unknown` that completes after Send again also completed) is booked and flagged `return_double_refund`; the owner settles it with the customer.
- **Double refund.** The form key, a status check under the Order lock, the partial UNIQUE on live attempts, and the start_refund request id.
- **Deadlocks.** Every writer takes the Order lock first. Lots are locked in one query; `test_returns_races.py` covers two receives, receive vs refund, two refunds, and refund vs gate settle.
- **Voided lot.** Restock is refused ("mark it damaged"). This is rare, because lots with sold units cannot be voided.
- **Profit timing.** The cost reversal is written at finish, not at receive. Owner profit is gross between the two; damaged cost is "at risk" from receive on.
- **Backwards compatibility.**
  - `start_refund` gains an optional keyword; `record_manual_refund` keeps its signature.
  - The `stk_move_shape` rewrite keeps every old row valid.
  - `Rule.channels` keeps every old rule online-only.
- **Performance.** The list is one query, paginated; the detail is a pinned query count; R17 uses aggregates and indexes (`finished_at`, `ReturnLine.variant`, `stk_move_kind_at`).
- **Shared DBs.** These are 5 migrations: ask before running them on a shared DB (CLAUDE.md §5).

## Verification
- **Static:** `ruff check .`, `ruff format --check .`, `mypy` (add the new modules to `files`), `lint-imports` (orders must not import payments), `python manage.py makemigrations --check --dry-run`, `python manage.py check`.
- **Unit:** `uv run --with pytest-xdist pytest apps -n 6 -p no:randomly`. It includes every test file named in the work packages and `apps/orders/tests/test_i18n.py`. It must cover:
  - every CHECK and trigger with raw writes, and the 0012 reverse refusing;
  - same-lot restock with `returned_qty` and the movement shapes, `DamagedLot` at the `OrderLineLot` cost, and `check_customer_returns` clean;
  - largest-remainder units over 3 partial returns summing to the line net;
  - balance 0 after manual, PayPal (fake client at the HTTP layer) and credit-only parts;
  - caps, overpaid refused, the allocation sum, replay of the form key, and `RuntimeError` inside `atomic`;
  - pending → refunding, then the gate → refunded with Partially returned / Returned for online and store orders;
  - a Tax Free event `why=returned`, with the record unchanged;
  - Verified kept, net profit, one refund mail;
  - privacy `open_return`, staff refused outside the window, owner exception;
  - pinned query counts on the list and detail.
- **e2e** (serial, at 360 and 1280):
  - `tests/e2e/test_returns_ui.py`:
    1. Sales → Returns in place (`window.__spa` kept);
    2. a staff New return from the order page;
    3. the owner approves;
    4. staff receive 1 back + 1 damaged (Stock +1, Damaged +1);
    5. the owner refunds cash → Refunded, the order is Partially returned;
    6. a second return of the rest → Returned;
    7. a direct load of each page;
  - `tests/e2e/test_return_request_ui.py`: My orders → Request return (IT and EN) → the portal shows Requested;
  - `tests/e2e/test_reports_ui.py`: R17 frame, PDF and Excel downloads, the page stays;
  - `test_spa_nav.py` and `test_mobile_layout.py` with the new pages.
- **ui-verifier** at 360/390/768/1280, light and dark, on:
  - `/portal/returns/` (empty, filtered), `/portal/returns/new/?order=<delivered>`, detail in each status (staff and owner), receive, refund (mixed PayPal + cash order), `/portal/reports/returns/`;
  - the storefront `/it/ordine/<n>/reso/` and the order page Returns card.
  - Expected: no horizontal scroll, taps ≥ 44 px, 16 px inputs, no console errors. Lighthouse mobile Perf ≥ 85 and A11y ≥ 90 on the list and the refund page.
- **Review:** reviewer + security-auditor, and an independent adversarial architect review of this plan and of the built code.

## Open questions for the owner (the build uses the default)
- **Q1 Slices:** A (portal end to end), then B (customer request), then C (R17); each can ship on its own.
- **Q2 Roles:** staff create, receive and check, and see prices paid only. The owner approves, rejects, refunds, adjusts with a reason, closes, and does write-off/repair as today.
- **Q3 Photos:** none in v1. The customer describes the problem in text; staff add a note.
- **Q4 Returnable:** `Product.returnable` (the toggle exists already). A one-time migration sets False for Fiori, Pasticceria and Gastronomia. Personalised items are unticked by hand. No category flag. Note: a **new** product in those categories still starts as returnable (`catalogue/models.py:94`); the owner unticks it on the form.
- **Q5 Window:** `return_window_days` = 30 from `delivered_at`. The owner may go outside it with a reason; customers and staff may not.
- **Q6 Amount:** per unit net of the coupon share (largest remainder, fixed order). Shipping only when the whole order comes back for a shop fault. The owner adjusts down, or up to what was paid, with a reason.
- **Q7 Method:** same as paid, per payment row. The form proposes PayPal first (oldest capture), then bank, card, cash, and the owner can edit each row's amount.
- **Q8 Return shipping:** the customer sends it back; no Sendcloud labels. BRD 09 §1 says the shop pays the return postage when the item was damaged or wrong. Default: the owner repays that postage by hand outside the system (the refund cap is what was paid), and the approved mail and the refund page say so.
- **Q9 Exchanges:** out of scope (a return plus a new sale).
- **Q10 Mails:** request received, approved (with instructions), rejected (with reason), refunded. Online orders with an email only; counter sales get no mail, as today.
- **Q11 Refunded vs Closed:** Refunded is final. Closed means finished with no money back. A closed return whose goods came back still counts for Partially returned / Returned.
- **Q12 Who can request online:** only logged-in account holders on their own online orders. Guests and counter customers ask the shop, and staff create the return.
- **Q13 One reason per return.** A customer with two different problems makes two requests.
- **Q14 Tax Free record after a return:** default: the record is never changed by the system (this overrides `docs/plan-023/plan.md:59`); the order gets a Tax Free review flag (`returned`) and the owner corrects the paper form by hand.

## Files the build depends on
- `apps/orders/services/ledger.py`
- `apps/payments/services/refunds.py`
- `apps/payments/services/gate.py`
- `apps/orders/transitions.py` (`assert_transition` refuses all store orders today)
- `apps/stock/models.py` (`stk_move_shape`, `OrderLineLot`)
- `apps/stock/services/fifo.py`
- `apps/orders/privacy.py` (line 89)
- `apps/orders/services/tax_free.py`
- `apps/payments/emails.py`
- `.importlinter`

## Adversarial review 1 (2026-12-25, independent architect)
Verdict: ready after binding changes. 2 blockers, 9 majors, 16 minors. The orchestrator checked the load-bearing evidence in the code before folding it in: `gate.py:500-513` (a COMPLETED refund is booked even on a failed/unknown attempt), `refunds.py:424-429`, `tokens.py:17-21`, `fulfilment/privacy.py:37`, `orders/services/maintenance.py:14-20`, `accounts/privacy_services.py:22-38`, `orders/privacy.py:108`, `docs/plan-023/plan.md:59`, D0011:65, `stock/tests/test_reservation_guards.py:157`.

**Blockers (both folded in):**
- **B1** The live-attempt UNIQUE included `completed`, so a late COMPLETED of a released attempt would roll back the gate's tx 2 and the verified PayPal money would never be booked. → index on `pending, unknown` only; a second completed attempt is flagged `return_double_refund`.
- **B2** A COMPLETED after a Drop re-ran `_finish` inside the gate's tx 2 (status not in the graph, cost row already there) and the tx failed. → settle on a final return only links the part (`return_refund_late`); revenue is read live from `value_weight`; the sync runs in a savepoint with the return triggers IMMEDIATE and never raises into the gate; tick `resync_return_parts`.

**Majors (all folded in):**
- M1 pending parts with no attempt: one refunding return per order, `mark_not_sent`, stuck-part alert.
- M2 sync decides per part from all its attempts.
- M3 `open_return` in `BLOCKER_CODES` + `BLOCKER_TEXT`; wait `max(30, return_window_days)`.
- M4 `label_open` uses `DONE_STATUSES`; `FINAL_STAMPS` gets both return statuses; tracking and link-time Verified decided.
- M5 AC9 overrides plan-023:59 (Q14).
- M6 gated money pages use `portal-plain`, links `hx-boost="false"`.
- M7 the `returned_qty` check also fires on movement INSERT.
- M8 return postage for a shop fault (Q8).
- M9 two existing tests that break are in A1 / A3b.

**Minors folded in:** m1 revenue cap, m2 PaymentInFlight on a double Send again, m3 UNIQUE (return, source), m4 guard texts, m5 ShortStockError → StaleOrder, m6 core keeps the checks, m7 credit-only mail wording (withdrawn exit = follow-up), m8 erase blanks `staff_note` too, m9 frozenset, m10 `returned` after `not_store`, m11 "whole order" and return rate defined, m12 approved-not-received alert, m13 Q4 note, m14 missing files, m15 `.po` in A3a, m16 early exit.

**Not verified by the reviewer:** PayPal's own behaviour (refusal list, request-id window); these are the sandbox assumptions already marked in `refunds.py`.

The built code gets its own adversarial review (CLAUDE.md §6) after slice A.
