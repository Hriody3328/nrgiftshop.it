# Plan 008: Portal operations
Status: **approved v1.1** (2026-12-17: owner approved with all Q1–Q11 defaults); **Build A built 2026-12-17**; **Build B built 2026-12-18** (part 1 customers + Verified + activity log; part 2 Sendcloud); live Sendcloud test pending the owner's keys (M2). · Created: 2026-12-17 · Requirement: [BRD 04](../BRD/04-portal.md) §2–§5, [BRD 02](../BRD/02-orders-payments.md) §2, §3, §7, §8, [BRD 00](../BRD/00-overview.md) Q21, Q27, Q31, D1, D2, D6, D7 · Decisions: [0001](../decisions/0001-stack-django-templates-htmx.md), [0004](../decisions/0004-payments-ledger.md), [0006](../decisions/0006-paypal-verification-gate.md), [0008](../decisions/0008-solid-coding-principles.md), [0009](../decisions/0009-mobile-first.md) · Builds on: plan-004 (stock, `rate_jumps`, low stock), plan-005 (transition table, ledger, counter sale), plan-006 (money panel, QR collect, refunds), plan-007 (cancel request, Verified, privacy registry), plan-017 (shop settings, users)

> **Library facts.** context7 was not available in this planning session. Two things are written from memory and **must be checked at build time**: Sendcloud API details (endpoint version v2 "parcels" vs v3, auth, the webhook signature header and secret, status ids, the tracking-number format) and carrier tracking URL templates. Check Sendcloud with context7 or the Sendcloud docs.
>
> **allauth re-auth (verified by the review in the installed package).** `.venv/Lib/site-packages/allauth/account/decorators.py:73-83`: with `allow_get=True` a GET skips re-auth entirely. `allauth/account/middleware.py:30-44` and `allauth/account/internal/flows/reauthentication.py:75-100`: a stale POST is **saved in the session** (POST fields and META, `httpkit.py:26-37`) and, after the password, **replayed through the view**; AJAX / HTMX requests get a JSON 401. So a POST is never lost: it can be executed later. Every re-auth-gated POST must therefore be replay-safe (§2.4 form keys, S04).
>
> **What this plan owns:**
> - the portal screens that run the shop day: Home, Orders list and detail with every staff action, Today's deliveries, Counter sale, Record payment, packing slip and receipt;
> - the owner-only extras: cost and profit, owner actions, non-PayPal money corrections, Customers + Verified tools, Activity log;
> - the `fulfilment` app: shipments, manual tracking, Sendcloud labels, webhook;
> - links in staff alerts;
> - removal of the plan-008 checkout go-live gap.
>
> **Out of scope** (and where it goes instead):
> - sorry-coupon button: built with plan-011; plan-011 Q6 says owner-only;
> - returns screen: plan-012;
> - reports and the "Reports" bottom-bar entry: plan-014;
> - erasure override "erase anyway": a follow-up plan before `CUSTOMER_ACCOUNTS_ENABLED=True` in production. It changes the privacy registry, the most sensitive code, and needs its own review;
> - "Unlink Google": plan-015 go-live, together with live Google OAuth. Customer accounts stay disabled in prod, and plan-008 must not depend on Google. The admin path in `docs/ops/google-oauth.md` stays;
> - an owner "resolved" action for FAILED PayPal webhooks: plan-015. Checkout is closed, so prod gets no webhooks before then;
> - Sendcloud live keys and the live test: plan-015;
> - route optimisation: later.

## 0. Already built (do not rebuild)
| What | Where |
|---|---|
| Status services: `confirm_b/c`, `reject`, `ship`, `ready`, `deliver`, `collect_and_deliver`, `refuse_delivery`, `start_cancel`, `abort_cancel`, `switch_to_c`, `reset_pin` | `apps/orders/services/lifecycle.py:98-411` |
| Ledger: `record_staff_payment`, `record_credit`, `reverse_staff_payment`, `record_manual_refund` (owner) | `apps/orders/services/ledger.py:119-297` |
| Review flag `flag_review`, owner `clear_review`, `revoke_verified_or_flag` | `apps/orders/services/review.py` |
| Customer cancel request (writes `cancel_requested_at` / `cancel_request_reason`, nothing clears them) | `apps/orders/services/cancel_request.py:40` |
| Counter sale `create_counter_sale` (customer link owner-only, coupon `NotImplementedError`) | `apps/orders/services/counter.py:41` |
| Staff read `staff_order_view`, `balance`, `ledger_summary`; owner read `owner_order_view` (cost) | `apps/orders/selectors.py:129-244`, `apps/orders/owner_selectors.py` |
| T37 test: staff modules never import `OrderCost` / `OrderLineCost` | `apps/orders/tests/test_staff_selectors.py:28-44` |
| Owner money panel (PayPal refunds, clear review, classify, unknown refunds; re-auth), Needs-review list, staff QR collect + poll | `apps/portal/payments/` |
| Receipt read `receipt_view(order)` | `apps/orders/customer_selectors.py:211` |
| Alerts: new order (C at placement, A at auto-confirm), deposit arrived, cancel requested (owner + staff); review, refused, PIN blocked, money (owners) | `apps/orders/emails.py:130`, `services/checkout.py:16-22`, `transitions.py:284`, `cancel_request.py:64`, `review.py:42`, `lifecycle.py:174,319` |
| `low_stock_count`, `low_stock` (`alerts.py` only re-exports them), `rate_jumps(since)` | `apps/stock/selectors/stock.py:387-395`, `apps/stock/selectors/rates.py:146` |
| `Carrier` sendcloud / own_staff / none and `cost_to_shop` on `ShippingMethod` | `apps/shop/models.py:192-211` |
| Private storage (labels) and `private_media` view | `config/settings/base.py:104-108`, `config/urls.py:47` |
| Placeholder menu items and empty pages | `apps/portal/menu.py:74-196`, `apps/portal/urls.py:21` |

## 1. Goal and acceptance criteria
**Goal:** staff run a full shop day from a 360 px phone: confirm, prepare, ship or hand over, collect the money, deliver, sell at the counter. The owner also sees cost, profit, money corrections, customers' Verified state and the activity log, and staff see none of these.

**ROADMAP done-when:**
- "Staff run a full day on a phone" = F01–F14, proved by e2e T47 and manual check M1.
- "The owner sees what staff cannot" = F15–F19 + S02, proved by T31 and T37.

### Functional (F). Build A = F01–F16; Build B = F17–F22
| # | Criterion |
|---|---|
| F01 | **Home** shows tappable cards, each opening a filtered list. All users: To confirm · To prepare · To collect (€ + count) · Deliveries · Cancel requests · Low stock · Today's sales (count + €). Owner also: Needs review · Today's profit · Rate jumps (7 days). |
| F02 | **Orders list:** tabs New · Confirmed · Shipped · All. Filters: to confirm, waiting for payment, ready for pickup, due, needs review, cancel requested, delivery method, counter sales. Search by number, name, email or phone while typing. Each row: number, customer, total, payment badge (Paid / Due € X / Unpaid / Settled), time, status, flags. |
| F03 | **Order detail:** status and payment badge; lines with variant, gift note and wrap; address with a map link; phone with call and WhatsApp links; email; staff ledger (no PayPal ids); credits; timeline with who and when; shipment and tracking; cancel request. Only the actions allowed now are shown (§2.3 matrix). |
| F04 | Confirm (B with deposit, C) and Reject (C, with reason). |
| F05 | Ship. Express (own staff) = "Out for delivery". Standard needs a carrier and a tracking number typed by hand (B adds a Sendcloud label). The customer mail and the tracking page show the tracking link. Staff may replace a wrong tracking number while Shipped (a new mail goes out). Pickup = Ready (PIN mail, as built). |
| F06 | Deliver (balance 0, PIN for pickup). **Collect & deliver**: exactly the balance, cash / card terminal (+ ref) / bank transfer (+ ref), never PayPal. **Show QR** opens the plan-006 collect screen; after a verified payment that screen links back to Deliver. Collect & deliver and Deliver also void the open PayPal attempts and expire the pay token (`fire_void_open_attempts(locked, "delivered")`), so a customer cannot pay by PayPal after a cash collect and leave the order overpaid. |
| F07 | Record payment (Confirmed / Shipped / Ready, amount ≤ balance). A double tap never records twice (§2.4). The "+" sheet "Record payment" opens a search of orders with a balance. |
| F08 | Refuse delivery (reason). Staff keep the shop default deposit outcome; the owner may choose. |
| F09 | Cancel. Staff only while nothing is paid (D2); the owner always. With money paid the order goes to Cancelling and the page links to the money panel for the refund. |
| F10 | **Cancellation requests:** Approve (= cancel, same D2 rules; the note is optional) or Decline (reason; the customer gets a neutral mail without the staff text). "Open" means `cancel_requested_at` set AND `cancel_request_closed_at IS NULL` AND status in (New, Confirmed): the filter, the Home card and the index use exactly this. Any cancel (plain, approve), expiry, reject, ship / ready or decline leaves the request out of "open"; a plain cancel closes it as approved; `abort_cancel` reopens it (§2.4). While a request is open, Ship / Ready show a warning and the request is shown on the detail page (Q11). |
| F11 | **Today's deliveries:** open Express orders (Confirmed "to take out", Shipped "out for delivery") sorted by CAP, then street. Each card: address + map, phone + call / WhatsApp, balance with an inline Collect & deliver, Show QR, Refused. "Open route in Maps" (≤ 10 stops). Bulk "Out for delivery" runs one transaction per order. |
| F12 | **Counter sale:** search variants, set quantities, server quote (active offers apply; coupon field hidden until plan-011), one non-PayPal payment of exactly the total, done → receipt. The POST carries `expected_total` (the total the UI showed); a mismatch (for example an offer ended) answers 409 with the new quote and records nothing. Owner may link a customer (search by email / phone / name; D6); the customer must have role customer, be active and not erased. A double submit creates one sale. |
| F13 | **Packing slip:** printable, no prices, gift notes in their own box. **Receipt:** printable "documento non fiscale" for any order. |
| F14 | Telegram alerts (Q31) carry a portal link to the order. Recipients as built (§2.8); no double new-order alert (§13 note 1). The `url` is added in every alert call site: `apps/orders/services/review.py:42`, `apps/orders/transitions.py:284`, `apps/payments/services/alerts.py`, `cancel_request.py`, `lifecycle.py`, `emails.py`. A1 owns all of them (§5). |
| F15 | **Owner-only on the detail page:** line cost, profit, shipping cost to shop, the order's activity log, a link to the money panel, and the actions Switch to pay-later, Reset PIN, Abort cancel, **Remove Verified** (a small wrapper over `accounts.services.revoke_verified` with owner check, required reason and re-auth; it lets the owner act "on the flagged order", the plan-007 follow-up). All need re-auth. Customer accounts stay off in production until B3 anyway. |
| F16 | Money panel (owner, re-auth) adds non-PayPal **credit**, **manual refund** and **reversal**, so a cash-paid cancel can finish. Limits (R5): a manual refund needs a reason code (`cancel` = order is Cancelling; `refused` = Delivery refused; `late` = final statuses; `correction` = only the overpaid part, never more) and is refused while a payment is in flight; a reversal is allowed in any status (to fix mistakes) but never while in flight. Every money-panel form (credit, manual refund, reversal, and the existing PayPal refund form, `apps/payments/services/refunds.py:182-241`) carries `expected_balance`, `expected_paid` (refund and reversal also `expected_row_left`) and a one-time `form_key` (§2.4, S04). |
| F17 | **Sendcloud label** for Standard orders: create, print (PDF), void before shipping, look up when the outcome is unknown. Manual tracking stays available at all times. |
| F18 | **Sendcloud webhook** updates the shipment's carrier status only. A "Carrier delivered" filter on the orders list gives a one-tap Deliver. Carrier "delivered" **never** marks the order Delivered. A carrier problem alerts owner and staff once. A webhook for a voided shipment (left behind after a retrack replaced a Sendcloud label) is ignored (200, `result=ignored`), never a 500. |
| F19 | **Customers:** list with level badge (Guest / Registered / Verified), orders, total paid and open balance; search; level filter. Detail page with orders and Verified history. Staff can read; the owner can Mark or Remove Verified with a reason (re-auth). Marking sends the "You are now Verified" mail. The reasons shown in the Verified history (`accounts/services.py:640`) are visible to the owner only; staff see the level and the dates. |
| F20 | **Activity log** (owner): newest first, filters by person, area and order number; "Older" paging; human labels; links to the object. |
| F21 | Sendcloud with no keys: nothing breaks. The label button is hidden, manual tracking works, and the webhook answers 404. |
| F22 | Label PDFs are purged 30 days after `Order.shipped_at` (or after the order reaches a final status, whichever is earlier), because `Shipment` has no column recording when it left `label_created`. Webhook bodies are blanked after 90 days. Erasure deletes and blanks both for the subject. |

### Security (S)
| # | Criterion |
|---|---|
| S01 | Every portal view needs owner or staff (anonymous → login, customer → 403). Owner-only views and actions answer 403 to staff, and the services refuse them too (`fresh_actor(owner_only=True)`). |
| S02 | Staff HTML never contains cost, profit, stock value, PayPal ids or the money panel link. The shared Home and detail views **do** import `owner_selectors` (inside role branches), so protection comes from role branches plus sentinel tests (cost 7.77 absent for staff) and from the pure staff modules (`portal_selectors`, `actions`, staff selectors) importing no cost model (T37 is extended). The detail page for an owner calls `owner_costs()` only, not `owner_order_view` (which repeats `staff_order_view`, `owner_selectors.py:12`). |
| S03 | Every write is a POST with CSRF, ends in PRG (303), and writes ActivityLog plus an OrderEvent where it applies (BRD 04 §5). |
| S04 | Money actions are idempotent against double taps **and against replay after re-auth** (allauth replays a stale POST, see Library facts). (a) Record payment carries `expected_balance`, checked **under the order lock**. (b) Collect needs the amount to equal the balance. (c) A counter sale carries a `sale_key` and `expected_total`. (d) Every money-panel form (credit, manual refund, reversal, PayPal refund) carries `expected_balance` + `expected_paid` (refund / reversal also `expected_row_left`), checked under the order lock (`StaleOrder`), and a one-time UUID `form_key`. The key is stored in a new table `orders.MoneyFormKey` (§6: `key` UUID is the **primary key**, plus `order`, `action`, `created_at`), inserted in the same transaction as the money row and also copied into the `OrderEvent.data` / `ActivityLog.data` it writes. Uniqueness is enforced by the primary key, not a read-then-write check: a second use raises `IntegrityError`, which the service turns into `StaleOrder` ("already done"), and the whole transaction rolls back. Why: a "refund 50" tapped twice on a payment row of 100 would otherwise write two refunds and two credits, finish a Cancelling order as Cancelled while the customer got only 50, and refund / credit rows are append-only so the ledger would stay wrong. |
| S05 | Owner money and risk actions need a fresh re-auth (300 s): money panel, switch to C, reset PIN, abort cancel, Verified grant / revoke / remove. The owner **cancelling a paid order** (paid ≠ 0) or choosing a refused-deposit outcome also counts (BRD 04 §4): `/act/` routes those to the owner confirm page with re-auth. Owner confirm views use `reauthentication_required` **without** `allow_get` (password before the form), `require_role` is the outermost decorator (staff get 403, never a password prompt), and re-auth-gated forms use no HTMX. `/act/` dispatches only from a fixed dict (unknown action → 400) and `expected_balance` is a required form field where §2.3 lists it. |
| S06 | Staff can never write a PayPal row: the existing `parse_method` check and DB CHECK stay; no form offers PayPal. |
| S07 | The webhook is checked with HMAC over the raw body before anything is stored. It is idempotent, its body is capped, only **failed signatures** are rate limited (a valid Sendcloud burst is never answered 429), and it never changes `Order.status` or money. |
| S08 | Label PDFs live in private storage and are served only to owner and staff, with `no-store` and `nosniff`. No PII goes into logs, ActivityLog or OrderEvent data. |
| S09 | Pages showing customer data send `Cache-Control: no-store`. Pages with POST forms send `Referrer-Policy: same-origin` (prod default; never `no-referrer`). No inline script or style (CSP). |

## 2. Approach

### 2.1 Build A / Build B (decided)
- **Build A: the phone day.**
  - Scope: F01–F16, the orders additions, and the `fulfilment` app with the `Shipment` model and **manual tracking** only.
  - It removes the plan-008 go-live gap.
  - It needs no outside service and no keys, so it can be reviewed and committed on its own.
  - Manual tracking is a complete Standard flow ("type the tracking number by hand" is the BRD fallback). So "staff run a full day" is met without Sendcloud.
- **Build B: automation and owner tools.**
  - Scope: F17–F22: the Sendcloud adapter, labels, webhook, the carrier-delivered list, Customers + Verified tools, and the Activity log.
  - Sendcloud cannot be tested live before the owner's account exists (plan-015), so it should not hold up A.
  - Customers and Activity log are owner reads with no dependency on the order flow.
  - I moved the Activity log to B (the caller suggested A). Reason: it only reads `ActivityLog`, and A is already the largest money-sensitive build.
- **The `Shipment` table is created fully in A** (Sendcloud columns nullable), so B adds only `SendcloudWebhookEvent` and no migration churns.

### 2.2 Layers (D0008)
```
apps.portal | apps.storefront      views, forms, templates (thin)
apps.payments                      unchanged
apps.fulfilment   (NEW layer)      Shipment, manual tracking, Sendcloud labels + webhook
apps.orders                        status, ledger, cancel requests, portal read models
... stock > catalogue > content > notify > shop > accounts > audit > core
integrations.sendcloud (NEW)       Protocol + HTTP client + fake (only fulfilment imports it)
```
- `.importlinter`:
  - add `apps.fulfilment` as its own layer line between `apps.payments` and `apps.orders`. A separate line keeps `test_payments_sits_between_the_ui_apps_and_orders` true;
  - add `apps.fulfilment` to the `paypal-ledger-writes` sources;
  - new forbidden contract: only `apps.fulfilment` may import `integrations.sendcloud`.
- `orders` never imports `fulfilment`. The shipped mail gets its tracking lines through a new hook, `orders.hooks.register_mail_extras` (§2.7).
- Read models that span orders and accounts go in `apps/orders/portal_selectors.py`, which imports no cost model. Owner figures go in `owner_selectors.py`.
- **Action availability** (which buttons to show) is a pure function in `apps/orders/actions.py`. The services stay the authority and re-check everything under the lock.

### 2.3 Action matrix
Every action is POST `/portal/orders/<number>/act/` with `action=<key>`, except the owner rows. `/act/` dispatches **only from a fixed dict** (unknown action → 400). An owner row's GET shows a confirm page **behind re-auth** (password before the form, no `allow_get`) and its POST acts; `require_role` is outermost, so staff get 403 and never see a password prompt. The owner `cancel` of a paid order and a refused-deposit outcome by the owner are not plain `/act/` actions: `/act/` redirects (303) to the owner confirm page. Buttons come only from `available_actions` (§2.4), also on the deliveries card.

| Key | Allowed when | Owner | Staff | Re-auth | Service | Own-order guard |
|---|---|---|---|---|---|---|
| `confirm` | New B with deposit in / New C, not expired, no review | ✔ | ✔ | — | `confirm_b` / `confirm_c` | ✔ (built) |
| `reject` | New C, paid 0, no review, nothing in flight (reason) | ✔ | ✔ | — | `reject` | — (decision below) |
| `ship` | Confirmed, express or standard, no review; standard needs carrier + tracking. Warns while a cancel request is open (Q11) | ✔ | ✔ | — | `fulfilment.services.shipping.ship_order` → `lifecycle.ship` | ✔ |
| `ready` | Confirmed pickup, no review. Warns while a cancel request is open (Q11) | ✔ | ✔ | — | `ready` | ✔ |
| `deliver` | Shipped / Ready, balance = 0 exactly, no review (+ PIN) | ✔ | ✔ | — | `deliver` | ✔ |
| `collect` | **Shipped / Ready only** (never Confirmed: `lifecycle.py:230-233`), balance > 0, no review, nothing in flight (+ PIN) | ✔ | ✔ | — | `collect_and_deliver` | ✔ |
| `pay` | Confirmed / Shipped / Ready, balance > 0, **nothing in flight** (`ledger.py:129`) | ✔ | ✔ | — | `record_staff_payment(expected_balance=)` | ✔ |
| `refuse` | Shipped / Ready, **nothing in flight** (`lifecycle.py:309`) (reason; deposit choice owner only; owner with paid ≠ 0 → confirm page + re-auth) | ✔ | ✔ | — / ✔ owner paid | `refuse_delivery` | ✔ |
| `cancel` | New / Confirmed, nothing in flight; staff: paid = 0; owner with paid ≠ 0 → confirm page + re-auth | ✔ | ✔ | — / ✔ owner paid | `start_cancel` (closes any open request as approved) | — |
| `approve_cancel` | as `cancel`, plus an open request (note optional; the service gets a fixed `gettext_noop` reason, never the customer's request text) | ✔ | ✔ | — / ✔ owner paid | `start_cancel(from_request=True)` | — |
| `decline_cancel` | New / Confirmed with an open request (reason) | ✔ | ✔ | — | `decline_cancellation` | — |
| `retrack` | Shipped with a live shipment | ✔ | ✔ | — | `fulfilment…replace_tracking` | ✔ |
| `switch_to_c` | New A/B (reason) **and the D1 rule of `lifecycle.py:385-393`** | ✔ | — | ✔ | `switch_to_c` | ✔ (built) |
| `reset_pin` | pickup, not final (reason) | ✔ | — | ✔ | `reset_pin` | — |
| `abort_cancel` | Cancelling, no ledger row since (reason); reopens the request | ✔ | — | ✔ | `abort_cancel` | — |
| `remove_verified` (Build A) | order's customer is Verified (reason) | ✔ | — | ✔ | owner wrapper over `accounts.services.revoke_verified` | n/a |
| money: clear review, PayPal refund, classify, **credit, manual refund, reversal** | money panel; forms carry the S04 keys | ✔ | — | ✔ | `review` / `refunds` / `ledger` | ✔ (built) |

**Overpaid orders** (balance < 0): no money action is offered to staff. `available_actions` returns an "owner must correct" state: the detail page shows a banner, `pay`, `collect`, `deliver` and Ship / Ready are hidden, and the owner sees the money-panel link (reversal or refund). A manual refund for an overpaid order is limited to the overpaid part (`correction`).
| B: `label` / `label_void` / `label_lookup` | Confirmed standard, carrier sendcloud | ✔ | ✔ | — | `fulfilment.services.labels` | ✔ |
| B: Verified grant / revoke | customer page (reason) | ✔ | — | ✔ | `orders.services.verified` | n/a |

**Own-order decision.** Today `reject`, `start_cancel` and `decline` have no `forbid_own_order`, and we keep it that way.
- None of them moves money towards the actor: reject needs paid = 0, and a staff cancel needs paid = 0.
- The owner is the trust root and must be able to cancel their own test orders.
- The counter sale already refuses linking the actor as the customer (`counter.py:55-60`).

### 2.4 Orders domain changes (all keep lock order V25)
- **`errors.StaleOrder(TransitionRefused)`**: "The order changed since you opened it." (409).
- **`ledger.record_staff_payment(..., expected_balance: Decimal | None = None)`**: after the order lock and `fresh_actor`, if `expected_balance` is given and differs from `balance(locked).balance`, raise `StaleOrder`. Existing callers are unchanged.
- **Money-panel guards (R1).** `ledger.record_credit`, `record_manual_refund`, `reverse_staff_payment` and `payments.services.refunds` (the PayPal refund form, `refunds.py:182-241`; fixed in A4 with the same keys) gain keyword arguments `expected_balance`, `expected_paid`, `expected_row_left` (refund and reversal only) and `form_key: UUID`. Order of checks, all inside the order lock and after `fresh_actor`: (1) compare the three expected values with the live ones, mismatch → `StaleOrder`; (2) insert `MoneyFormKey(key=form_key, order, action)`, `IntegrityError` → `StaleOrder("already done")`; (3) write the row. Unit of work stays one transaction, so a refusal after step 2 rolls the key back too. The forms render the three values and a fresh `uuid4` as hidden fields on every GET.
- **Money-panel limits (R5).** `record_manual_refund` takes `reason_code` (`cancel` | `refused` | `late` | `correction`) and enforces: `cancel` ⇒ status Cancelling; `refused` ⇒ Delivery refused; `late` ⇒ final statuses; `correction` ⇒ amount ≤ overpaid part (`paid − total`, never more); every code ⇒ no payment in flight (same `in_flight` hook as the PayPal refund limits, `refunds.py:98-117`) and amount ≤ `row_left`. `reverse_staff_payment` is allowed in any status (to fix mistakes) but refused while a payment is in flight. A manual refund on a live Confirmed order is therefore refused (it would write an equal credit and make the order deliverable with nothing paid).
- **`lifecycle.start_cancel(order, *, actor, reason, from_request: bool = False)`**:
  - `start_cancel` itself **closes any open request as approved** (`closed_at=now`, `outcome="approved"`, event `cancel_request_approved`), so a plain cancel no longer leaves a request "open" forever (today `lifecycle.py:329-342` closes nothing);
  - `from_request` only adds the check "the request must be open" (`cancel_requested_at` set and `cancel_request_closed_at` null, else `TransitionRefused`);
  - `start_cancel` requires a reason (`lifecycle.py:79-83`). Approve passes a fixed `gettext_noop` text and the optional note goes only to the ActivityLog `note` field. **Never copy `cancel_request_reason` into `OrderEvent`** (plan-007 rule, `cancel_request.py:61`);
  - it is a parameter, not an outer wrapper, because `_flag_if_overpaid` must stay outermost. An outer `atomic()` would roll back the flag `_flag_on` writes after a refusal (`lifecycle.py:63-72`).
- **Request lifecycle (R4).** "Open" = requested AND `cancel_request_closed_at IS NULL` AND status in (New, Confirmed). Expiry, reject, ship / ready and the other paths that leave New / Confirmed do not need to write the columns: the status clause makes the request not open. `abort_cancel` **reopens** the request (`closed_at=NULL`, `outcome=""`) when the cancel had closed one. `can_request_cancel` already returns false once closed (`customer_selectors.py:202-206`), so A1 does not touch that. A1 adds `cancel_request_declined` to `CUSTOMER_EVENTS` (`selectors.py:193-208`), otherwise A2's storefront label never shows.
- **`cancel_request.decline_cancellation(order, *, actor, reason) -> Order`**:
  - `transaction.atomic()` → `lock_order` → `fresh_actor` (staff / owner) → status New or Confirmed and the request open (else `CancelNotAllowed`);
  - set the closed fields with outcome `declined`;
  - `add_event("cancel_request_declined", actor, reason=text)` (staff text stays in the event, as the privacy notice already says), then `log`;
  - `emails.cancel_declined(order)` queues `order_cancel_declined` (no staff text), dedupe `order-<pk>-cancel-declined`.
  - `request_cancellation` already answers `already=True` while `cancel_requested_at` is set, so there is one request per order.
- **`emails.on_event`:** a `cancelled` mail is also sent when `order.cancel_requested_at` is set, even if `_told(order)` is False (the customer asked).
- **Counter sale (`counter.py`):**
  - `counter_quote(lines) -> Quote` is the extracted pure quote (the same code `create_counter_sale` uses), for the live preview.
  - `create_counter_sale(..., sale_key: str = "", expected_total: Decimal | None = None)`:
    - order of work (R3): **advisory lock and key lookup come first, the quote after** (today the quote runs before the lookup, `counter.py:63-74`, so a replay could fail instead of returning the sale). With a key: inside the transaction, first `placement._advisory_locks([key], prefix="sk:")` (lock step 0; prefix `sk:`, not `ck:`, so it never collides with checkout keys), then look up `Order(checkout_key=f"store:{actor.pk}:{key}")`;
    - a hit returns that order unchanged (no quote, no payment). The stored key contains the actor id, so another actor's identical key is simply a different key and creates a second order; there is no "other actor" refusal;
    - otherwise quote, then compare with `expected_total`; a mismatch raises the existing `PriceChanged` (`errors.py:56`) and the view answers 409 with the new quote. The payment equals the quoted total, which now equals what the UI showed;
    - the order is created with that `checkout_key` (`Order.checkout_key` is unique, 64 chars; verify the CHECKs in T08);
    - `sale_key` must be a UUID hex;
    - the linked customer (owner only) must have role customer, be active and not erased (`ValidationFailed` otherwise); today only "not the actor" is checked (`counter.py:55-60`).
- **Public balance helpers in `selectors.py`** (partly fixes plan-006 follow-up "private `_SIGNED` import": `customer_selectors.py:21` still imports it, so A1 also switches that import to the public helper, or the follow-up stays open):
  - `annotate_balance(qs)` adds `paid_sum`, `credit_sum`, `balance_due` (Coalesce + Subquery over `Payment` with the same sign rules, and over `OrderCredit`);
  - `balances(orders) -> dict[int, Balance]` replaces `portal/payments/selectors._balances`. `_SIGNED` stays exported for compatibility.
- **Hooks and shipping check (R7).** `orders.hooks` gains a `ship` check (`register_ship_check` / `fire_ship_check`); `lifecycle.ship` (`lifecycle.py:149`) calls it under the lock. Fulfilment registers it and enforces Q6 (Standard needs a live shipment with tracking), so **every** path to Shipped enforces Q6, not only `ship_order`.
- **Void attempts on delivery (R9).** `collect_and_deliver` and `deliver` call `fire_void_open_attempts(locked, "delivered")` and expire the pay token inside the same transaction.
- **`orders/actions.py`** (pure, no DB):
  - `ActionState(status, channel, option, method, needs_review, paid, balance, in_flight, role, request_open, pin_blocked, expired, deposit_in, has_live_shipment)`;
  - `available_actions(state) -> frozenset[str]` per §2.3, including the "nothing in flight" conditions, the D1 rule for `switch_to_c`, and the overpaid "owner must correct" state (balance < 0). The deliveries card and the detail page both draw their buttons from it;
  - `action_state(order, *, role, bal, in_flight, request_open, has_live_shipment) -> ActionState`.
- **`orders/portal_selectors.py`** (no cost imports; added to T37's list):
  - `order_list(*, tab, filters, method, channel, q) -> QuerySet[Order]`: `annotate_balance` plus `item_count` (Subquery Sum qty); ordering `-created_at, -id`;
  - `home_counts(*, day: date) -> HomeCounts`: one conditional `aggregate()` over Order for every count; one query for the to-collect sum; one for today's sales;
  - `deliveries() -> list[DeliveryRow]`: express, Confirmed / Shipped, `annotate_balance`, order `addr_cap, addr_street, id`;
  - `payable_orders(q, limit=20)`;
  - `counter_variants(q, limit=20)`: name, label, SKU, price, available via `stock.selectors.stock.available_for`; active only;
  - `order_page(order_id) -> OrderPage`: `staff_order_view` + actor display names (one query) + request state + `in_flight` (hook) + `pin_blocked`.
- **`owner_selectors.profit_between(start, end) -> Decimal`**: Σ `OrderLineCost.profit` of orders delivered in the window.
- **`owner_selectors.owner_costs(order_id)`** (R14): returns only the cost and profit block. The owner detail page calls `staff_order_view` once (inside `order_page`) plus `owner_costs`, never `owner_order_view` (which repeats `staff_order_view`, `owner_selectors.py:12`), to stay inside the 25-query budget.
- **Day boundaries**: `Europe/Rome` (`TIME_ZONE`), using `timezone.localdate()` and `make_aware` at midnight.

### 2.5 Fulfilment (Build A: manual; Build B: Sendcloud)
**`Shipment`** (full schema in §6):
- `source` manual | sendcloud;
- `status` `label_pending | label_created | in_transit | delivered_by_carrier | problem | voided`;
- partial unique: one non-voided shipment per order.

`apps/fulfilment/carriers.py`:
- `CARRIERS: dict[str, CarrierInfo(name, url_template | None)]` for brt, gls, poste, sda, dhl, ups, other;
- templates are `https://` only and the number is `quote()`d; `other` has no link;
- **the templates are verified by the builder.**

`services/shipping.py`:
```python
def ship_order(
    order_id: int, *, actor: Actor, carrier: str = "", tracking_number: str = ""
) -> Shipment | None:
    """Confirmed -> Shipped. Standard: carrier + tracking required unless a live Sendcloud
    label exists; Express: no shipment row. One transaction."""


def replace_tracking(
    order_id: int, *, actor: Actor, carrier: str, tracking_number: str, reason: str
) -> Shipment:
    """Shipped only: void the live shipment, add a manual one, queue `order_tracking` mail."""
```
`ship_order` steps:
1. `atomic()`;
2. `lock_order` (step 1);
3. `fresh_actor`, `forbid_own_order`;
4. lock this order's `Shipment` rows (step 1b, like the payment attempts; documented in V25);
5. validate the tracking number (`^[A-Za-z0-9-]{4,40}$`, upper-cased) and the carrier key;
6. **under the lock, check status = Confirmed and no live shipment** (R7), else `TransitionRefused`; only then insert `Shipment(manual)`, or use the live `label_created` one. An `IntegrityError` from `ful_one_live` (a double tap that slipped through) is caught and turned into `TransitionRefused`, never a 500;
7. call `lifecycle.ship(locked, actor=who)` (a nested savepoint: the same row lock is held, so any refusal rolls back the shipment too). `lifecycle.ship` also runs the `orders.hooks` ship check (§2.4) that fulfilment registers, so Q6 holds on every path;
8. log `shipment.created {"source", "carrier"}`.

The initial status of a manual shipment is `in_transit` (it is created at the moment of shipping; there is no label stage). `ful_manual_shape` allows it (§6). Build B normalises Sendcloud tracking numbers (strip spaces, upper-case, drop characters outside `[A-Z0-9-]`) before tx2, and if the result still fails the `^[A-Z0-9-]{4,40}$` CHECK the label stays `label_created` with an empty `tracking_number` and the page shows "tracking pending".

The "shipped" event mail reads the shipment through the hook (§2.7).

`selectors.py`:
- `live_shipment(order_id)`;
- `tracking_for_customer(order) -> TrackingInfo | None` (Shipped / Delivered only);
- B adds `with_shipment(qs)` (Subquery annotations `ship_status`, `ship_tracking`) and `carrier_delivered_ids()`.

**Sendcloud (Build B):**
- `integrations/sendcloud/` mirrors `integrations/paypal/`: `protocol.py`, `client.py` (`HttpSendcloudClient` on `requests`, Basic auth with public + secret key, connect 3 s / read 12 s, no retries), `fake.py` (scripted answers, call log, asserts no DB transaction is open), `signature.py`, and `__init__.get_sendcloud_client()` plus `is_configured()`.
- Protocol:
  - `create_parcel(ParcelRequest) -> Parcel`
  - `get_parcel(id) -> Parcel`
  - `find_parcels(external_reference) -> list[Parcel]`
  - `label_pdf(id) -> bytes` (checks the `%PDF-` magic)
  - `cancel_parcel(id) -> None`
- Typed errors: `NotConfigured`, `Rejected(message)` (definite 4xx), `Unknown` (timeout / 5xx), `NotFound`, `InvalidResponse`.
- `verify_signature(raw, header, secret) -> bool` uses `hmac.compare_digest`.
- No generic GET-by-URL.
- `ParcelRequest`: recipient name, street, city, CAP, country `IT`, phone, email, weight g, `external_reference = Shipment.external_ref` (UUID), order number, shipping method id. Nothing else.
- `services/labels.py`. One HTTP call per request, never under a lock (plan-006 S15):
  - `create_label(order_id, *, actor, weight_g=None) -> Shipment`:
    - tx1: order lock → Confirmed, standard, method carrier `sendcloud`, configured, no live shipment → insert `Shipment(sendcloud, label_pending)`;
    - HTTP `create_parcel`;
    - tx2: order lock → shipment lock → `label_created`, parcel id, tracking, carrier;
    - on `Rejected`: `voided` + reason;
    - on `Unknown`: it stays `label_pending` and the page offers "Check again".
    - Default weight = Σ `Variant.weight_g × qty`; 500 g per line when it is missing. The owner can override it on the form.
  - `lookup_pending(shipment_id, *, actor)` → `find_parcels(external_ref)` → found: `label_created`; none: `voided`, so a new label may be made.
  - `label_pdf(shipment_id) -> bytes`: the first open downloads the PDF and stores it in `private` storage at `fulfilment/labels/<id>/<uuid4>.pdf`; later opens read the file.
  - `void_label(shipment_id, *, actor, reason)`: Confirmed only → HTTP `cancel_parcel` → tx: `voided`.
  - Tick `fulfilment_void_orphans` (hourly, ≤ 10 per run): cancels labels of orders that became Cancelled / Expired / Rejected while `label_created`.
- `services/webhooks.py` `receive(raw_body, signature_header) -> str`:
  - verify → parse;
  - `event_key = sha256(raw_body)`;
  - one transaction: insert `SendcloudWebhookEvent` (a unique clash is a duplicate → `ok`);
  - find the shipment by `sendcloud_parcel_id`;
  - **ignore voided shipments** (`result=ignored`, 200): a voided row left after a retrack would break `ful_voided` and answer 500, so Sendcloud would retry forever;
  - apply only when the event timestamp is newer than `carrier_status_at` (safe against out-of-order delivery);
  - lock order is **Order before Shipment** everywhere; the webhook and the orphan tick take no Order lock after a Shipment lock (they do not lock Order at all in the webhook, and the tick locks Order first);
  - map the status with `carrier_status.py` to `in_transit / delivered_by_carrier / problem / voided`;
  - on `problem`: `alert_portal_users(f"shipment-{id}-problem-{code}", …)` with a portal link.
  - **It never calls an orders service.** An unknown parcel → `result=unknown_parcel`, 200.
  - The status-id mapping is verified against the Sendcloud docs.
- Ticks: `fulfilment_purge` (daily) deletes label files 30 days after `Order.shipped_at` (or the order's final status, whichever is earlier; no new Shipment column), and blanks webhook `raw_body` after 90 days. `fulfilment_void_orphans` (hourly).
- `checks.py`:
  - `fulfilment.E001`: keys partly set;
  - `fulfilment.E002`: the fake client outside test settings;
  - `fulfilment.W001`: Standard active with carrier `sendcloud` but no keys ("manual tracking only").
- `privacy.py`: `FulfilmentSection`, rank between orders and payments. It finds the subject's orders through `s.captured["order_ids"]` (`payments/privacy.py:44-51`). Blocker: `label_open` (a live Sendcloud label on an order that is not final; erasure waits until the label is voided). Export: carrier + tracking numbers. Erase: delete label files, blank matching webhook bodies. Registered in `FulfilmentConfig.ready()`.
- **No keys:** `is_configured()` is False → the label UI is hidden, the webhook answers 404, and manual tracking works.

### 2.6 Owner Verified tools (Build B)
- `accounts.services.grant_verified(user, source, *, actor=None, reason: str = "")`: the reason goes into the log data (`reason[:200]`).
- `apps/orders/services/verified.py` (orders, because it mails, and accounts cannot import notify). **A1 creates the file with `owner_revoke_verified` only** (Build A "Remove Verified" on the order's owner block, F15); B3 adds `owner_grant_verified`:
```python
def owner_grant_verified(customer_id: int, *, actor: Actor, reason: str) -> bool
def owner_revoke_verified(customer_id: int, *, actor: Actor, reason: str) -> bool
```
- Both:
  - `fresh_actor(owner_only=True)` and a required reason;
  - the target must be an active, non-erased **customer** (else `ValidationFailed` → 404 in the view);
  - only the profile lock is taken (step 7).
- On a real grant, queue `customer_verified`, dedupe `customer-verified-<uid>-owner-<log id>` (plan-007 R21).
- Revoke sends no mail (plan-007).
- Read models:
  - `accounts.selectors.search_customers(q, limit=10)` (A1, for the counter sale) and pure `level_of(...)`;
  - `apps/orders/customer_list_selectors.py`: `customer_rows(q, level)` annotates orders count, paid total (Σ signed payments on Delivered / Partially returned) and open balance (Σ `balance_due > 0` over non-final orders) with Subqueries; `customer_card(user_id)` adds Verified history from ActivityLog.

### 2.7 Mail and alerts
- `orders.hooks`:
  - `MailExtras = Callable[[Order, OrderEvent], dict[str, str]]`, `register_mail_extras`, `fire_mail_extras`;
  - `emails.on_event` merges the extras into the context before queuing;
  - fulfilment registers `shipped_extras`, which returns `carrier_name`, `tracking_number`, `tracking_url` for `shipped`.
- `order_shipped` templates gain a tracking block. Express wording: "out for delivery today".
- New mail `order_tracking` (replace tracking), queued by fulfilment through a new public `emails.queue_customer_mail(order, template, context, dedupe_key)`.
- New mail `order_cancel_declined`.
- **Money mails for cash / manual money (Q10).** Today only PayPal money sends "Payment received" / "Refunded" (`payments/emails.py:30-43`; BRD 02 §7 asks for both). With the Q10 default: Collect & deliver and Record payment queue "Payment received" (dedupe on the payment id), and a manual refund queues "Refunded" (dedupe on the refund row id). Credits and reversals send no mail. A1 owns the template and the orders-side call; payments' mail code is not edited.
- Alerts:
  - `_common._alert(..., url="")` and `alert_owners/alert_portal_users(..., url="")`;
  - the `generic` Telegram and email templates print the link when present;
  - `emails.portal_order_url(order)` = `SITE_URL + f"/portal/orders/{number}/"` (a string, no import of portal);
  - orders-app callers with an order pass `url`;
  - `order_new_alert` gets `url`.

### 2.8 Telegram recipients (as built, Q4)
| Event | To | Dedupe |
|---|---|---|
| New order (C at placement, A at auto-confirm) | active owners + staff | `order-<pk>-alert-<uid>` |
| B deposit arrived, "please confirm" | owners + staff | `order-<pk>-deposit-<uid>` |
| Cancel requested | owners + staff | `cancel_req:<pk>-<uid>` |
| Needs review, refused, PIN blocked, money / PayPal | owners | as built |
| **B: carrier problem** | owners + staff | `shipment-<id>-problem-<code>-<uid>` |

### 2.9 Go-live gap
- In `orders/checks.go_live_gaps()`, the hard-coded line `the plan-008 order screens (not built yet)` becomes `_portal_gap()`.
- It returns a gap when `apps.portal` or `apps.fulfilment` is not installed, when `reverse()` fails for `portal:orders`, `portal:order_detail` (`number="NR-2000-000001"`), `portal:order_act`, `portal:deliveries` or `portal:counter_sale`, **or while any of these named routes still resolves to the A0 stub view** (a view function marked `placeholder=True`; `_portal_gap()` checks `resolve(url).func.placeholder`). So the gap cannot close until A3 and A4 replace the stubs. These are URL names as strings, not an import.
- Still needed to open checkout (not code-gated here, for `docs/ops` and plan-015): the PayPal live check and the staff-summary task (already gaps), the legal terms approved (plan-009), Q8 company data, CAP lists and shipping set (plan-017 screens), at least one owner with Telegram linked (recommended), Sendcloud optional (manual tracking).

## 3. Rejected alternatives
| Alternative | Why not |
|---|---|
| Everything in one build | Sendcloud cannot be tested live yet, and a mixed review of money flows plus an HTTP integration is weaker. A gives the full phone day. |
| Process the Sendcloud webhook in a tick (like PayPal) | It writes no money and needs no re-fetch. Storing and applying it in one transaction is atomic, and a crash answers 500 so Sendcloud retries. |
| Let carrier "delivered" set Delivered | BRD and data-model forbid it: Delivered needs balance 0, the review guard and FIFO consumption. Staff confirm with one tap. |
| A separate `cancel_request` table | Two columns on `Order` keep the request next to the order. The plan-007 trigger freezes only named columns, so new ones are writable (checked in T15). |
| Clearing `cancel_requested_at` on decline | The customer could request again in a loop, and the record would be lost. |
| `ActionState` logic in templates or views | It duplicates the transition table. One pure function is tested once as a matrix. |
| Paginator `COUNT(*)` on the activity log | The table only grows. Keyset paging by `(at, id)` stays fast. |
| Server-side PDF for slip and receipt | plan-007 Q1: browser print / Save as PDF. |
| DRF for the webhook | One endpoint; plain Django as in plan-006. |

## 4. Owner questions (Q1–Q11; defaults are used if not answered; none blocks Build A)
| # | Question | Default |
|---|---|---|
| Q1 | Sendcloud: build the real client now (fake-tested) and test it live when you give the keys, or postpone Sendcloud entirely to go-live? | Build now (Build B), live test at plan-015. **Blocks only the live test.** |
| Q2 | Packing slip: an A4/A5 HTML print page with **no prices** and gift notes in their own box? | Yes |
| Q3 | Block "pay later" (C) while any order of the customer needs review? | No: the owner "Remove Verified" button on the flagged order (Build A, F15) and the "Check a Verified customer" alert are enough. Customer accounts stay off in production until B3 anyway |
| Q4 | Telegram recipients as in §2.8 (new orders and cancel requests to staff too; money and review to owners only), with a portal link in each? | Yes |
| Q5 | When a cancellation request is declined, the customer gets a short neutral mail ("your order goes ahead; contact us") without the staff's reason? | Yes |
| Q6 | Standard (courier) orders can be marked Shipped only with a tracking number (typed or from a label)? | Yes |
| Q7 | After you remove Verified by hand, should the customer's next paid delivery restore it (BRD rule), or stay removed until you grant it? | Next paid delivery restores it |
| Q8 | Staff may open the customer list (names, phones, total paid) read-only; only you change Verified or link a customer to a counter sale? | Yes |
| Q9 | Phone bottom bar stays Home · Orders · + · Stock · More until plan-014 adds Reports? | Yes |
| Q10 | Should the customer get the mails "Payment received" and "Refunded" also for cash / card / bank money and manual refunds taken in the shop (today only PayPal money sends them)? | Yes for "Payment received" (Collect & deliver and Record payment) and yes for "Refunded" (manual refund) |
| Q11 | While a customer's cancel request is open, should Ship / Ready be blocked, or only show a warning? | Warn only; the request is shown on the detail page (F10) |

## 5. Work packages
No two packages own the same file, with one stated exception: A0 creates the two url modules with stub routes, which A3 and A4 then own and rewrite.
- **Single owner of the shared files (R6):** `apps/orders/services/review.py`, `apps/orders/transitions.py` and `apps/payments/services/alerts.py` (F14 `url` argument) → **A1**. `apps/payments/services/refunds.py` (PayPal refund form keys) → **A4**. `static/portal/css/orders.css` → **A3**; `static/portal/css/sales.css` (deliveries, counter, record payment, money-panel additions) → **A4**. The gap-assert edits in `apps/orders/tests/test_counter_access.py:256` and `apps/payments/tests/test_checks.py:126` → **A5** (they can only go green once A3 and A4 have replaced every stub).
- **Stubs (A0).** A0 registers **every Build A route name of §7** (`orders`, `orders_per_page_pref`, `order_detail`, `order_act`, `order_owner_action`, `order_slip`, `order_receipt`, `deliveries`, `deliveries_out`, `record_payment`, `counter_sale`, `counter_find`, `counter_quote`, `counter_customers`, `counter_done`) with one stub view in `apps/portal/placeholder.py` marked `placeholder=True`. A3 and A4 can therefore `reverse()` each other's routes (Home → deliveries, T44 "Deliver" link, `next=`) before the other package is done, and `_portal_gap()` (§2.9) keeps reporting a gap while any of those names still resolves to the stub.
- English msgids only.
- A5 / B6 own every `.po`/`.mo`, `pyproject.toml` and the docs.
- Each WP runs its tests with its own `TEST_DB_NAME` and **ends with the full `pytest -q` green**.

### Build A
| WP | Owns (C create / M modify) | Depends on |
|---|---|---|
| **A0 Portal wiring** | C `apps/portal/placeholder.py` (one stub view, `placeholder=True`), C `apps/portal/orders/__init__.py`, `apps/portal/orders/urls.py` (stub routes), `apps/portal/sales/__init__.py`, `apps/portal/sales/urls.py` (stub routes); M `apps/portal/urls.py` (**splices** the two `urlpatterns` lists in above the catch-all, as `apps/portal/urls.py:12-22` already does with `*urlpatterns`; no `include()`); C `apps/portal/tests/test_placeholder_routes.py` (every Build A name reverses and resolves to a stub); M `apps/portal/menu.py` (paths: orders `/portal/orders/`, deliveries `/portal/deliveries/`, counter-sale + counter-sale-new `/portal/counter-sale/`, record-payment `/portal/record-payment/`); M `apps/portal/tests/test_portal.py` (menu assertions) | — |
| **A1 Orders domain** | M `apps/orders/models.py`, C `apps/orders/migrations/0007_portal_ops.py`, M `errors.py`, `selectors.py`, `owner_selectors.py`, `hooks.py`, `emails.py`, `checks.py`, `customer_selectors.py` (`cancel_request_outcome` in `owner_extras`; the `_SIGNED` import at line 21), M `selectors.py` (`CUSTOMER_EVENTS` + `cancel_request_declined`, `selectors.py:193-208`), M `transitions.py` (alert `url`, line 284), M `services/{_common,lifecycle,ledger,counter,cancel_request,review}.py` (`review.py:42` alert `url`), C `services/verified.py` (`owner_revoke_verified` only; B3 adds grant), M `apps/payments/services/alerts.py` (alert `url` only); C `apps/orders/actions.py`, `portal_selectors.py`; M `apps/accounts/selectors.py` (`search_customers`); C `templates/notify/order_cancel_declined/{email.html,email.txt,email_subject.txt,telegram.txt}`, `templates/notify/order_tracking/{…}`, `templates/notify/order_cash_received/{…}`, `templates/notify/order_manual_refunded/{…}` (Q10); M `templates/notify/order_shipped/*`, `order_new_alert/*`, `generic/*`; tests C `apps/orders/tests/{test_portal_selectors,test_actions_matrix,test_cancel_request_review,test_cancel_request_lifecycle,test_counter_key,test_counter_total_and_customer,test_record_payment_stale,test_money_form_keys,test_manual_refund_limits,test_void_on_deliver,test_ship_check_hook,test_remove_verified,test_balance_annotation,test_alert_links,test_migration_0007}.py`, C `apps/accounts/tests/test_search_customers.py`, M `test_staff_selectors.py` (add `portal_selectors`, `actions`) | A0 |
| **A2 Fulfilment (manual)** | C `apps/fulfilment/{__init__,apps,models,admin,errors,carriers,selectors,mail,hooks}.py` (`hooks.py` registers the ship check and the mail extras in `ready()`), `apps/fulfilment/services/{__init__,shipping}.py`, `apps/fulfilment/migrations/0001_initial.py`; M `config/settings/base.py` (INSTALLED_APPS); M `.importlinter`, M `tests/test_architecture.py` (fulfilment layer test); M `apps/storefront/views/tracking.py` (tracking block, `EVENT_LABELS` + `cancel_request_declined`), M `templates/storefront/orders/tracking.html`, `_owner_extras.html` (declined pill); tests C `apps/fulfilment/tests/{test_models,test_shipping,test_mail_extras,test_tracking_page}.py` | A1 |
| **A3 Portal orders + Home** | own `apps/portal/orders/urls.py` (replaces the A0 stubs of its routes); C `apps/portal/orders/{views,views_actions,views_owner,forms,texts,present}.py`; M `apps/portal/views.py` (Home), M `templates/portal/home.html`; M `apps/portal/selectors.py` (`orders.per_page`); C `templates/portal/orders/{list,_rows,_pager,detail,_head,_actions,_more,_customer,_lines,_money,_shipment,_timeline,_owner,_request,owner_action,slip,receipt}.html`; C `static/portal/css/orders.css` (includes the sticky action bar bottom padding, §8), `static/portal/js/print.js`; tests C `apps/portal/tests/{orders_fixtures,test_orders_list,test_order_detail,test_order_actions,test_order_owner_actions,test_home,test_slip_receipt}.py` | A1, A2 |
| **A4 Sales pages + money panel** | own `apps/portal/sales/urls.py` (replaces the A0 stubs of its routes); C `apps/portal/sales/{views_deliveries,views_counter,views_record,forms}.py`; C `templates/portal/deliveries/{list,_card}.html`, `templates/portal/counter/{sale,_find,_quote,_customers,done}.html`, `templates/portal/record_payment.html`; C `static/portal/css/sales.css`; M `apps/portal/payments/{views,forms}.py` (actions `credit`, `manual_refund`, `reverse`; hidden `expected_*` + `form_key` fields; owner confirm views re-auth without `allow_get`, `require_role` outermost, no HTMX), M `apps/payments/services/refunds.py` (PayPal refund form: same `expected_*` + `form_key` guards, `refunds.py:182-241`), M `apps/portal/payments/selectors.py` (use `orders.selectors.balances`), M `templates/portal/payments/{order,_collect_status}.html` (forms; "Deliver now" link); tests C `apps/portal/tests/{test_deliveries,test_counter_sale,test_record_payment_page,test_money_panel_manual,test_money_panel_replay}.py`, C `apps/payments/tests/test_refund_form_keys.py` | **A1 and A2** (A4 calls A2's `ship_order` for the deliveries bulk "Out for delivery"; A3 only for link names, which A0's stubs already provide) |
| **A5 Integration A** | M `locale/{it,en}/LC_MESSAGES/django.po/.mo`; M `pyproject.toml` (mypy: `apps/orders/actions.py`, `apps/orders/portal_selectors.py`, `apps/fulfilment/models.py`, `carriers.py`, `mail.py`, `selectors.py`); C `tests/e2e/test_orders_ui.py`, M `tests/e2e/test_mobile_layout.py` (portal pages list); docs: M `docs/architecture/{data-model,process-flows}.md`, `docs/ops/paypal.md` (gap sentence), `docs/ROADMAP.md`, `docs/plan-011/plan.md` (change log: migration → `0008`, sorry coupon at its build), C `.x/.test/plan-008-manual.md`; **M `apps/orders/tests/test_counter_access.py:256` and `apps/payments/tests/test_checks.py:126`** (gap assert goes from "gap present" to "gap gone"; T13) | A0–A4 |

Order: A0 → A1 → A2 → A3 ∥ A4 → A5. (A3 and A4 run in parallel only because A0's stubs make every cross-reverse resolve; A4 needs A1 **and** A2.) Each WP ends green without touching another WP's files; the go-live gap closes only in A5's green run.

### Build B
| WP | Owns | Depends on |
|---|---|---|
| **B1 Sendcloud adapter** | C `integrations/sendcloud/{__init__,protocol,client,fake,signature}.py`, C `tests/integrations/test_sendcloud_client.py` | Build A committed |
| **B2 Fulfilment Sendcloud** | M `apps/fulfilment/{models,apps,selectors}.py`; C `apps/fulfilment/migrations/0002_sendcloudwebhookevent.py`; C `apps/fulfilment/services/{labels,webhooks,purge}.py`, `apps/fulfilment/{views,urls,checks,privacy,carrier_status,tasks}.py`; M `config/urls.py` (`path("fulfilment/", include("apps.fulfilment.urls"))` outside i18n); M `config/settings/{base,test,prod}.py` (§12 keys; test = fake + `SENDCLOUD_FAKE_ALLOWED=True`; prod refuses partial keys); M `.importlinter`, M `tests/test_architecture.py`; tests C `apps/fulfilment/tests/{test_labels,test_webhook,test_purge,test_checks,test_privacy}.py` | B1 |
| **B3 Customers + Verified** | M `apps/accounts/services.py` (`reason`), M `apps/accounts/selectors.py` (`level_of`); M `apps/orders/services/verified.py` (A1 created it with `owner_revoke_verified`; B3 adds `owner_grant_verified`), C `apps/orders/customer_list_selectors.py`; C `apps/portal/customers/{__init__,urls,views,forms}.py`; C `templates/portal/customers/{list,_rows,detail,verified}.html`; tests C `apps/orders/tests/{test_owner_verified,test_customer_list}.py`, `apps/portal/tests/test_customers_pages.py` | Build A |
| **B4 Activity log** | M `apps/audit/models.py` (index), C `apps/audit/migrations/0003_activitylog_at_id.py`, M `apps/audit/selectors.py` (`activity_page(*, actor_id, area, object_type, object_id, before_id, limit=50)`); C `apps/portal/activity/{__init__,urls,views,labels}.py`, `templates/portal/activity/list.html`; tests C `apps/audit/tests/test_activity_page.py`, `apps/portal/tests/test_activity_pages.py` | Build A |
| **B5 Portal Sendcloud UI + wiring** | M `apps/portal/orders/{views,views_actions,urls}.py`, M `templates/portal/orders/{list,_shipment,_actions}.html` (label actions, carrier-delivered filter); M `apps/portal/urls.py` (customers, activity includes), M `apps/portal/menu.py` (customers `/portal/customers/`, activity-log `/portal/activity-log/`), M `apps/portal/selectors.py` (`customers.per_page`); tests C `apps/portal/tests/test_order_labels.py` | B2, B3, B4 |
| **B6 Integration B** | locale; `pyproject.toml` (mypy: `apps/fulfilment/{checks,privacy,carrier_status}.py`, `apps/orders/customer_list_selectors.py`); C `tests/e2e/test_customers_activity_ui.py`; docs: C `docs/ops/sendcloud.md`, M `docs/architecture/data-model.md` §8, `docs/ROADMAP.md`, `docs/decisions/` none | B1–B5 |

Order: B1 ∥ B3 ∥ B4 → B2 → B5 → B6.

## 6. Data and migrations
Everything is **additive**. Nothing is destructive and no backfill is needed (new columns are null or blank, `MoneyFormKey` is a new empty table). Run each migration forward and back on a **copy** of the dev DB, never the shared one: `createdb -T nrgift_dev nrgift_p8_copy`, then point a settings override at it (§11 Commands).

**orders `0007_portal_ops`** (A1). plan-011's planned `0007_coupon_guards` becomes `0008` and is rebased on this migration (A5 notes it in plan-011).
| Change | Detail |
|---|---|
| `Order.cancel_request_closed_at` | DateTime null |
| `Order.cancel_request_outcome` | Char 10, blank, `"" / approved / declined` |
| CHECK `ord_cancel_req_outcome` | outcome in ('', 'approved', 'declined') AND (closed_at IS NULL) = (outcome = '') AND (closed_at IS NULL OR cancel_requested_at IS NOT NULL) |
| Index `ord_review` | (`-id`) WHERE `needs_review` |
| Index `ord_cancel_open` | (`cancel_requested_at`) WHERE `cancel_requested_at IS NOT NULL AND cancel_request_closed_at IS NULL AND status IN ('new', 'confirmed')` (same predicate as the F10 definition of "open") |
| New model `MoneyFormKey` | `key` UUID **primary key** (the one-time `form_key`), `order` FK PROTECT, `action` Char 20 (`credit / manual_refund / reverse / paypal_refund`), `created_at`. Index (`order`). No row is ever updated or deleted. Its primary key is what makes a second use fail (S04) |
| Index `ord_open_delivery` | (`delivery_method`, `status`) WHERE status IN ('confirmed', 'shipped', 'ready_for_pickup') |
| Index `ord_delivered_at` | (`-delivered_at`) WHERE `delivered_at IS NOT NULL` (today's sales, customer totals) |

Tabs use the existing `ord_status_created`. Search uses seq scans (volume < 10k orders/year; revisit with `pg_trgm` if needed).

**fulfilment `0001_initial`** (A2): `Shipment`
| Field | Type / rule |
|---|---|
| `order` | FK `orders.Order` PROTECT, `related_name="shipments"` |
| `source` | `manual / sendcloud` |
| `status` | `label_pending / label_created / in_transit / delivered_by_carrier / problem / voided` |
| `external_ref` | UUID unique (Sendcloud `external_reference`) |
| `carrier_code` (20), `carrier_name` (60) | from `CARRIERS` or Sendcloud |
| `tracking_number` (40, blank) | CHECK `tracking_number = '' OR tracking_number ~ '^[A-Z0-9-]{4,40}$'` |
| `tracking_url` (300, blank) | CHECK `'' OR LIKE 'https://%'` |
| `sendcloud_parcel_id` | BigInteger null, unique |
| `label_file` | FileField(storage `private`), null |
| `weight_g` | PositiveInteger null |
| `carrier_status_code` (20), `carrier_status_text` (120), `carrier_status_at` (null) | last webhook |
| `created_by` FK User PROTECT null, `created_at`, `voided_at` null, `voided_by` FK null, `void_reason` (200) | |
| Constraints | partial unique `ful_one_live` (order) WHERE status ≠ 'voided'; CHECK `ful_manual_shape`: source = manual ⇒ parcel null AND tracking ≠ '' (a manual shipment starts as `in_transit`); CHECK `ful_sendcloud_shape`: source = sendcloud ⇒ status IN ('label_pending', 'voided') OR parcel NOT NULL; CHECK `ful_voided`: (status = 'voided') = (voided_at IS NOT NULL) |
| Index | (`status`, `-carrier_status_at`) WHERE status = 'delivered_by_carrier' |

**fulfilment `0002_sendcloudwebhookevent`** (B2): `event_key` (64, unique, sha256 hex), `action` (60), `parcel_id` BigInteger null (indexed), `status_code` (20), `event_at` (DateTime null), `raw_body` (bytea null, blanked after 90 d), `received_at`, `processed_at`, `result` (`ok / ignored / unknown_parcel / stale / error`), `error_text` (200).

**audit `0003_activitylog_at_id`** (B4): `Index(F("at").desc(), F("id").desc(), name="audit_at_id")`.

## 7. URLs and API contract
Portal routes (namespace `portal`). Every one needs owner or staff unless marked. Pages with PII send `no-store`. POSTs answer **303** (success and refusals as messages; role errors → **403**; unknown order → **404**; wrong method → **405**).
| Name | Path | Methods | Access | Notes |
|---|---|---|---|---|
| `home` | `/portal/` | GET | O/S | owner cards extra |
| `orders` | `/portal/orders/` | GET `?tab=&f=&m=&ch=&q=&page=` | O/S | `HX-Request` → `_rows.html` partial |
| `orders_per_page_pref` | `/portal/orders/per-page/` | POST | O/S | 303 |
| `order_detail` | `/portal/orders/<number>/` | GET | O/S | number `^NR-\d{4}-\d{6}$`, else 404 |
| `order_act` | `/portal/orders/<number>/act/` | POST `action`, fields per action, optional same-site `next` | O/S per §2.3 | 303 to `next` or detail `#<action>`; fixed action dict, unknown action → 400; owner + paid ≠ 0 cancel / refuse → 303 to `order_owner_action` |
| `order_owner_action` | `/portal/orders/<number>/owner/<switch-to-c\|reset-pin\|abort-cancel\|remove-verified\|cancel\|approve-cancel\|refuse>/` | GET, POST `reason` + the §2.3 `expected_*` and `form_key` fields | owner; `require_role` outermost, then `reauthentication_required` **without** `allow_get` | GET shows the confirm page only after the password; staff 403 without a prompt; no HTMX; the POST may be replayed by allauth after re-auth, so it is replay-safe (S04); POST 303. `cancel`, `approve-cancel` and `refuse` here are the paid-order / deposit-outcome cases that `/act/` redirects to |
| `order_slip` / `order_receipt` | `/portal/orders/<number>/slip/`, `…/receipt/` | GET | O/S | print pages |
| `deliveries` | `/portal/deliveries/` | GET | O/S | |
| `deliveries_out` | `/portal/deliveries/out/` | POST `order[]` | O/S | one tx per order; message "n done, m refused" |
| `record_payment` | `/portal/record-payment/` | GET `?q=` | O/S | |
| `counter_sale` | `/portal/counter-sale/` | GET, POST `sale_key`, `expected_total`, lines, method, reference, optional customer | O/S | POST 303 → `counter_done`; `expected_total` mismatch → 409 with the new quote, nothing recorded |
| `counter_find` | `/portal/counter-sale/find/` | GET `?q=` | O/S | partial |
| `counter_quote` | `/portal/counter-sale/quote/` | POST `variant[]`, `qty[]` | O/S | 200 `_quote.html`; 422 same partial with errors |
| `counter_customers` | `/portal/counter-sale/customers/` | GET `?q=` | **owner** | partial; staff 403 |
| `counter_done` | `/portal/counter-sale/done/<number>/` | GET | O/S | store orders only |
| money panel (existing) | `/portal/payments/orders/<number>/` | POST `action=credit\|manual_refund\|reverse` (+ amount, reason, `reason_code` for manual refund, payment) and, on every money form including the PayPal refund, hidden `expected_balance`, `expected_paid`, `expected_row_left` (refund / reversal), `form_key` | owner; `require_role` outermost, re-auth without `allow_get` | 303; `StaleOrder` → message "The order changed, reopen the page", nothing written |
| B `order_label` / `order_label_void` / `order_label_lookup` | `/portal/orders/<number>/label/`, `…/label/void/`, `…/label/lookup/` | POST | O/S | 303 |
| B `order_label_pdf` | `/portal/orders/<number>/label.pdf` | GET | O/S | `application/pdf`, inline, `no-store`, `nosniff`; 404 without a label; 502 page when Sendcloud fails |
| B `customers` / `customer_detail` | `/portal/customers/`, `/portal/customers/<int:user_id>/` | GET | O/S | non-customers → 404 |
| B `customer_verified` | `/portal/customers/<int:user_id>/verified/<grant\|revoke>/` | GET, POST `reason` | owner + re-auth | 303 |
| B `activity` | `/portal/activity-log/` | GET `?actor=&area=&order=&before=` | owner | 50 rows |

Action POST fields: `confirm` —; `reject`, `cancel`, `decline_cancel`, `refuse` `reason` (≤ 300); `refuse` + `deposit` (owner); `approve_cancel` `note` (optional); `ship` `carrier`, `tracking_number` (standard); `retrack` + `reason`; `deliver` `pin`; `collect` `method`, `amount` (hidden = shown balance), `reference`, `pin`; `pay` `method`, `amount`, `reference`, `expected_balance` (hidden, **required**; a missing value → 400).

**Sendcloud webhook (B2)**:
```
POST /fulfilment/sendcloud/webhook/        (csrf_exempt, outside i18n_patterns)
Header: Sendcloud-Signature: <hex HMAC-SHA256(raw body, SENDCLOUD_SECRET_KEY)>   ← verify header name/secret
Body (JSON ≤ 64 KB): {"action": "parcel_status_changed", "timestamp": <ms>,
                      "parcel": {"id": <int>, "tracking_number": "...", "status": {"id": <int>, "message": "..."}}}
200 {"ok": true}       stored + applied / ignored / unknown parcel / duplicate / stale
400 {"code": "bad_request"}     valid signature, bad JSON or shape (stored with result=error)
401 {"code": "bad_signature"}   nothing stored
404                     Sendcloud not configured
405 / 413 / 429 (only for repeated **failed signatures** per IP, Retry-After; valid bursts are never limited) / 500 (DB error → Sendcloud retries)
A voided shipment → 200 ignored (never 500).
```

## 8. UI (mobile first; 360 px first; taps ≥ 44 px; no horizontal page scroll; desktop ≥ 1024 may use 20 px taps by owner decision)
| Page | States | 360 px | Desktop | Queries |
|---|---|---|---|---|
| Home | normal; all zero ("Nothing waiting"); owner extras | Date line; 2-column grid of whole-card links (≥ 72 px): count big, label small; To collect shows €; owner cards after a divider; "Latest orders" (5 rows) | 4 columns + latest orders table | ≤ 12 |
| Orders list | rows; empty per tab ("No orders here"); search no results; HTMX error → keep old rows + banner | Sticky search (48 px) → tab chips (own scroll box) → "Filters" `<details>` sheet; card rows ≥ 64 px: line 1 number · time · status pill; line 2 name · total · payment badge; line 3 icons (method, ⚠ review, ✋ cancel request); phone scroll window like products | `.p-table` columns + numbered pager + rows-per-page | ≤ 10, constant for 20 / 100 rows |
| Order detail | per status; review banner (owner: link to money panel); request banner with Approve / Decline; PIN blocked; in flight ("payment being processed"); store order read-only; 409 / stale message | Head card (number, status, badge, method, option, time); customer card with three 48 px icon buttons (Call, WhatsApp, Map) + address; Items, Money, Timeline as `<details>` (Items open); **sticky bottom bar** with the primary action full width (e.g. "Collect € 42,00 & deliver"), placed **above** the portal bottom bar (`bottom: var(--portal-bottombar-h)` + safe-area inset) and the page gets `padding-bottom` of both bars' heights plus 16 px, so at 360 px neither bar covers the last content or the other bar; "More actions" sheet with reason forms; owner block (cost / profit, activity, owner actions) last | Two columns: left items / money / timeline, right actions / customer / shipment / owner block | ≤ 25, constant in lines and events |
| Owner action confirm | password prompt first (re-auth, no `allow_get`); GET; 422 reason missing; 409 stale order | Card: question, reason textarea, danger button full width, Cancel link | same, max 560 px | ≤ 8 |
| Today's deliveries | list; empty ("No deliveries today"); some refused in bulk (message) | "Open route in Maps" + "Out for delivery (n)" buttons; cards: CAP · street, name, map / call / WhatsApp buttons, balance pill, inline Collect form (method select, reference, button) or Deliver, Show QR, Refused (`<details>`) | 2 cards per row | ≤ 8 |
| Record payment | search; results; empty | Search field + result rows (number, name, Due € X) → detail `#pay` | table | ≤ 6 |
| Counter sale | empty ticket; lines; quote errors (422 inline); stock short (409 message); price changed (409 + new quote); done page | Search field with result chips (name, variant, price, available); ticket lines with − / qty / + (44 px) and remove; owner "Customer (optional)" search; sticky bar: Total, method select, reference, "Complete sale" | left search, right ticket | page ≤ 8; quote ≤ 6 |
| Counter done | ok | Big check, order number, total, buttons Receipt / New sale | same | ≤ 5 |
| Packing slip / receipt | print | Single column, `@media print`, Print button (`data-print`, hidden in print) | A4 | ≤ 6 |
| Money panel additions | forms, 422 / 409 messages | Three `<details>` forms (Credit, Refund cash / card / bank, Reverse a payment) under the ledger | same | as built + 1 |
| B Customers | list; empty; filter chips Guest / Registered / Verified | Search + chips; cards: name, level badge, orders · paid · open balance | table | ≤ 8 constant |
| B Customer detail | normal; erased (hidden); owner actions | Level card, contact, Verified history list, orders (10, pager), owner buttons Mark / Remove Verified → confirm page | 2 columns | ≤ 10 |
| B Activity log | rows; empty; filters | Filter `<details>`; rows: time, who, what (label), object link; "Older" button | table | ≤ 8 (object labels batched per type) |
| B Label | none / pending ("Check again") / created (Print, Void) / voided | In the shipment section of the detail | same | +1 |

HTMX is used only for the orders search (`hx-get`, `delay:350ms`, target `#p-list`, `hx-push-url`), the counter find / quote / customer search, and the existing QR poll. Everything else is plain POST + 303 and works without JS.

New text: English msgids, Italian tu-form. Service messages are translated through `apps/portal/stock/texts.translate` (existing pattern).

## 9. Security and privacy
| Threat | Mitigation |
|---|---|
| Staff sees cost or profit | Separate owner selectors and template block; T37 extended; sentinel test (cost 7.77 absent for staff) |
| Staff acts on owner-only things | View 403 + service `owner_only` (both tested) |
| Double tap records money twice | `expected_balance` under the lock; collect exact amount; `sale_key` (prefix `sk:`) + advisory lock before the quote + `expected_total`; money-panel forms: `expected_*` + one-time `form_key` (`MoneyFormKey` primary key) |
| Re-auth replays an old money POST | allauth stores the stale POST and replays it after the password. Confirm views re-auth **before** the form (no `allow_get`), no HTMX there, and every gated POST is replay-safe through the `form_key` and `expected_*` checks (a stale replay is refused) |
| Staff reach a password prompt or an owner view | `require_role` is the outermost decorator: staff get 403 before re-auth |
| Manual refund makes an unpaid order deliverable | Reason-code limits and in-flight check in the service (§2.4); reversal refused while in flight |
| Customer pays by PayPal after cash collect | Delivery voids open attempts and expires the pay token |
| Staff fakes PayPal money | Unchanged: no PayPal method in forms, service, DB CHECK |
| Staff makes a friend Verified via a counter sale | Customer link owner-only (service + view) |
| Own-order abuse | `forbid_own_order` on confirm, ship, ready, deliver, collect, pay, refuse, retrack, label; decision for reject / cancel in §2.3 |
| Unattended owner phone | Re-auth (300 s) on every owner money and risk action |
| CSRF / open redirect | CSRF on all POSTs, `next` same-site only (`safe_next`), Referrer same-origin |
| Webhook spoofing / replay / flood | HMAC with `compare_digest` before storing; event-key dedupe; stale timestamps ignored; voided shipments ignored; 64 KB cap; rate limit on failed signatures only; it changes only `Shipment` |
| Label PDF leaks an address | Private storage, staff / owner view, `no-store`, purge 30 d, erasure deletes |
| PII in logs | ActivityLog and event data hold ids, codes, carrier and field names only; tracking numbers are not logged; the free-text reason lives in `OrderEvent.reason` / the Verified log as built |
| SSRF via carrier links | Fixed `https` templates with a quoted number; no user-supplied URL is stored |
| Sync worker blocked | One Sendcloud call per request, ≤ 15 s; label fetched on demand; retries only in ticks |

## 10. Risks
| # | Risk | Handling |
|---|---|---|
| R1 | Sendcloud API details differ from this plan (version, signature header, status ids) | Adapter isolates them; B1 verifies with context7 or the docs and a recorded fixture; manual tracking is always there |
| R2 | allauth re-auth **replays** a stale POST (it is serialized into the session and executed through the view after the password; with `allow_get=True` a GET skips re-auth entirely; HTMX gets a 401) | Owner confirm views use `reauthentication_required` **without** `allow_get` (password before the form); `require_role` outermost; no HTMX on gated forms; every gated POST is replay-safe (`form_key` + `expected_*`, S04); T35 covers a stale POST → re-auth → replay acts exactly once, and a stale replay is refused. (The v1.0 text "re-auth loses a POST / the POST comes fresh" was wrong.) |
| R3 | `_flag_on` lost under an outer transaction | `from_request` is a parameter of `start_cancel`, not a wrapper (§2.4); T10 checks the Overpaid flag survives |
| R4 | Migration number clash with plan-011 | plan-008 takes `0007`; plan-011 note (A5) |
| R5 | Query growth on Home and list | Conditional aggregates and Subquery annotations; `django_assert_max_num_queries` caps |
| R6 | "Today" off by an hour at midnight | Europe/Rome day boundaries; T04 has a 23:30 UTC case |
| R7 | Orphan labels cost money | Void before shipping; hourly orphan void tick; owner sees label state |
| R8 | Trigger `orders_order_frozen()` blocks the new columns | T15 updates them on New and Confirmed orders after 0007 |
| R9 | Staff phones without Telegram miss alerts | Email fallback (built); Home cards show everything waiting |
| R10 | Sendcloud gets customer PII | It is a processor: the privacy page must name it (plan-009 note) |
| R11 | Double-submitted money-panel form writes two append-only rows | `MoneyFormKey` + `expected_*` under the order lock; T43 |
| R12 | A request stays "open" forever after a plain cancel / expiry | "Open" includes the status clause; `start_cancel` closes it; `abort_cancel` reopens it; T10 / T11 |
| R13 | Webhook for a voided shipment loops with 500 | Ignored with 200 (T54) |

## 11. Verification
### Tests (pytest; each WP its own `TEST_DB_NAME`)
**A1.**
- T01: `annotate_balance` / `balances` equal `balance()` on a table of ledgers (payments, refunds, reversals, reinstatements, credits).
- T02: `order_list` tab / filter / search matrix on ~15 fixture orders.
- T03: list query count is constant for 5 and 50 orders.
- T04: `home_counts` (C new, B with deposit, A excluded, expired excluded; to-collect sum; cancel requests; needs review; sales at a 23:30 UTC boundary).
- T05: `profit_between`; `portal_selectors` and `actions` import no cost model.
- T06: `available_actions` matrix (including "nothing in flight" for `pay` / `refuse` / `reject`, the D1 rule for `switch_to_c`, `collect` hidden on Confirmed, and the overpaid "owner must correct" state), plus a ~20-row service cross-check (shown ⇒ the service accepts; hidden ⇒ it refuses).
- T07: `expected_balance` mismatch → `StaleOrder`; a double submit records once; a missing `expected_balance` → 400 at the view.
- T08: `sale_key` replay returns the same order, one payment, stock consumed once, **even when an offer ended between the first call and the replay** (lookup before quote); two threads → one order; a store order with `checkout_key` passes all CHECKs; prefix `sk:` does not collide with a checkout `ck:` lock. **Removed:** "another actor's key → refused" (impossible with the key format `store:{actor.pk}:{key}`).
- T08b: price drift: `expected_total` ≠ quote → `PriceChanged`, 409 with the new quote, nothing recorded. Invalid customer link (staff user, inactive, erased) → `ValidationFailed`.
- T09: `counter_quote` total equals the created order total; refusal codes.
- T10: approve (unpaid → Cancelled; paid + owner → Cancelling; paid + staff → refused, request stays open; closed / outcome / event; Overpaid flag kept; the event does not contain `cancel_request_reason`; approve passes the fixed reason, the note is optional).
- T10b: request lifecycle: plain cancel closes the request as approved; expiry / reject / ship leave it out of the "open" filter, the Home count and the index predicate (status clause); `abort_cancel` reopens it; `from_request` on a closed request → refused.
- T11: decline (outcome, event reason, one `order_cancel_declined` mail without staff text, later request → `already`, Shipped → refused; `cancel_request_declined` is in `CUSTOMER_EVENTS`).
- T12: cancelled mail for a requested unpaid A order.
- T13: `_portal_gap()` reports a gap while any named route is missing **or resolves to an A0 stub** (`placeholder=True`), and no gap once A3 / A4 replaced them. The gap-assert edits (`test_counter_access.py:256`, `payments/tests/test_checks.py:126`) happen in A5, not A1. A0's `test_placeholder_routes.py` asserts all Build A names reverse and are stubs.
- T14: alert contexts carry the portal URL and no new PII (`review.py`, `transitions.py`, `payments/services/alerts.py` included).
- T15: 0007 forward / back; CHECKs; the trigger allows the new columns; `MoneyFormKey` primary key refuses a duplicate.
- T16: `search_customers` (customers only, erased excluded, ≤ 10).
- T17: money-panel service guards (R1, R5): a double submit of "refund 50" on a payment row of 100 writes **one** refund row and **one** credit; `expected_balance` / `expected_paid` / `expected_row_left` mismatch → `StaleOrder`; the same `form_key` twice → refused; manual refund refused on Confirmed, while a payment is in flight, above `row_left`, above the overpaid part for `correction`, and with a reason code that does not match the status; reversal allowed in any status but refused in flight.
- T18: `collect_and_deliver` / `deliver` void the open PayPal attempts and expire the pay token; a later PayPal capture attempt is refused (R9).
- T19: ship check hook (R7): `lifecycle.ship` on a Standard order without a live shipment → `TransitionRefused` even when called without `ship_order`; `ship_order` double submit (second call after Shipped, and a forced `ful_one_live` clash) → `TransitionRefused`, never `IntegrityError`; `owner_revoke_verified` (owner only, reason required, customer role check, logged).

**A2.**
- T20: Shipment constraints.
- T21: `ship_order` standard without tracking → 422; with tracking → shipment, Shipped, shipped mail with the tracking link; express without shipment; pickup refused; **double submit** (two calls in a row, and two threads) → one shipment, one Shipped, the second answers `TransitionRefused` (no 500).
- T22: review flag / own order / in flight inherited; a refusal rolls back the shipment.
- T23: `replace_tracking` (Shipped only, voids the old one, one `order_tracking` mail).
- T24: carrier URL quoting; `other` has no link.
- T25: the tracking page shows carrier + link only to `can_view` viewers when Shipped / Delivered; declined pill on the order page.

**A3.**
- T30: list access (anon → login, customer 403, staff 200), tabs, HTMX partial, per-page pref, query cap.
- T31: detail staff vs owner (sentinel cost, profit, money link, PayPal ids absent for staff), `no-store`, 404, store order read-only.
- T32: every §2.3 staff action via POST → 303 + message + ActivityLog + OrderEvent (incl. wrong PIN counted, tampered collect amount refused, staff paid cancel refused).
- T33: own-order 403.
- T34: CSRF enforced; GET on `act` → 405.
- T35: owner actions (re-auth per R2): staff get 403 and **no** password prompt (`require_role` outermost); an owner with a stale session is sent to re-auth **before** the GET confirm page (no `allow_get`); a stale POST is stored, the password replays it and it acts **exactly once**; a second replay of the same POST (same `form_key`) is refused; a replay with changed `expected_*` values is refused; reason required (422); no HTMX attributes on the gated forms; owner cancel of a paid order and owner refused-deposit outcome via `/act/` → 303 to the confirm page with re-auth; unknown `/act/` action → 400.
- T36: slip has no prices and has gift notes; receipt totals; no inline script / style.
- T37: Home cards per role, ≤ 12 queries; owner detail page ≤ 25 queries with `owner_costs()` (no `owner_order_view` call); sentinel test: shared Home / detail views show no cost to staff although they import `owner_selectors` (S02).
- T37b: request banner on the detail page; Ship / Ready show the Q11 warning while a request is open; "Remove Verified" visible to the owner only, with re-auth; overpaid order shows the "owner must correct" banner and no staff money buttons.
- T38: menu items are real pages.

**A4.**
- T40: deliveries (express only, CAP order, inline collect, bulk out one tx per order with partial failure); card buttons come from `available_actions` (no Collect / QR / Refused on a Confirmed order).
- T41: record-payment lookup.
- T42: counter sale (cash, card needs ref, short stock 409 message, price changed 409 with the new quote, double submit one order, owner links customer → Verified + mail, invalid customer refused, staff customer search 403, no coupon field).
- T43: money panel credit / manual refund / reversal (owner + re-auth, staff 403; a cash cancel finishes after the manual refund). **Double submit of each form writes one row** (and one credit for a refund); **a replay after re-auth (R2) writes one row**; stale `expected_*` → message and nothing written; the PayPal refund form (`refunds.py:182-241`) carries the same keys and refuses a second use (`apps/payments/tests/test_refund_form_keys.py`); reason-code limits show only the allowed codes.
- T43b: cash / manual money mails (Q10 default): "Payment received" after Collect & deliver and Record payment, "Refunded" after a manual refund, one mail each (dedupe), none for credit / reversal.
- T44: QR paid state links to Deliver.

**A5.**
- T45: routes reverse; `compilemessages` clean.
- T46: `lint-imports` + `tests/test_architecture.py` (fulfilment layer).
- T47: e2e staff day at 360 px (staff and the orders for the day seeded by ORM through a fixture / helper in `tests/e2e/` using the existing order factories, like `tests/e2e/test_stock_ui.py:139`: one C order New, one express Confirmed with a balance, one standard Confirmed, one pickup Confirmed, one order with an open cancel request; no clicking through the storefront checkout); the sticky action bar and the portal bottom bar do not overlap at 360 px. Flow: Home → confirm C → deliveries → out for delivery → collect cash & deliver → ship standard with tracking → counter sale → record payment. The owner sees profit; staff do not.
- Mobile layout check at 360 / 390 / 768 / 1280 on every new page.

**B.**
- T50: HTTP client with a mocked `requests` (body fields, auth, timeouts, error mapping, PDF magic, no PII in logs); fake asserts no open transaction.
- T51: `create_label` two-phase (pending → created; Rejected → voided; Unknown → pending → lookup; a double tap refused by `ful_one_live`).
- T52: PDF private, staff / owner only, headers, cached, purged 30 d after `Order.shipped_at` / final status; Sendcloud tracking numbers normalised before tx2 (a number that still fails the regex leaves tracking empty, no CHECK error).
- T53: void before shipping only.
- T54: webhook (bad signature 401 and nothing stored; valid → status; duplicate; stale timestamp; unknown parcel; **voided shipment → 200 ignored, no 500**; carrier delivered leaves the order Shipped with no Delivered event; problem alerts once; 413; 404 unconfigured; 429 only after repeated bad signatures, **a burst of valid events is never 429**; no Order lock taken after a Shipment lock).
- T55: checks E001 / E002 / W001.
- T56: privacy erase deletes labels and blanks bodies (orders found through `captured["order_ids"]`); `label_open` blocker while a live label exists on a non-final order; export lists tracking.
- T57: `customer_rows` levels, counts, paid, open balance; constant queries; erased hidden.
- T58: owner grant / revoke (reason logged with actor, mail on a real grant only, staff refused, non-customer 404, re-auth).
- T59: customer detail; Verified-history reasons visible to the owner only.
- T60: activity page (owner only, keyset stable under inserts, filters, batched object links, query cap).
- T61: label UI states and the carrier-delivered filter → Deliver.
- T62: e2e customers, activity log, label pages at 4 widths.

**Manual (`.x/.test/plan-008-manual.md`).**
- M1: a staff member's phone day on the dev server: every action once, alerts arrive in Telegram with a working link.
- M2: Sendcloud sandbox / test account label + webhook once the owner gives keys (B, Q1).

### Commands (this PC: no `uv`)
```
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check .
.venv/Scripts/mypy
.venv/Scripts/lint-imports
.venv/Scripts/python manage.py check
.venv/Scripts/python manage.py makemigrations --check --dry-run
TEST_DB_NAME=test_plan008 .venv/Scripts/python -m pytest -q
.venv/Scripts/python manage.py compilemessages -l it -l en
# migration forward/back tests run ONLY on a COPY of the dev DB; never migrate the shared nrgift_dev:
createdb -T nrgift_dev nrgift_p8_copy
# settings override: config/settings/{dev,test}.py read DATABASE_URL (`env.db`), so export COPY_URL = the dev URL with the database name nrgift_p8_copy
# (built from the .env credentials in the shell; never read or print .env into the chat):
DATABASE_URL=$COPY_URL .venv/Scripts/python manage.py migrate
DATABASE_URL=$COPY_URL .venv/Scripts/python manage.py migrate orders 0006
DATABASE_URL=$COPY_URL .venv/Scripts/python manage.py migrate
DATABASE_URL=$COPY_URL .venv/Scripts/python manage.py migrate fulfilment zero
DATABASE_URL=$COPY_URL .venv/Scripts/python manage.py migrate
dropdb nrgift_p8_copy
# fallback if the env override is not honoured: a throwaway settings module under .x/.tmp/ (on PYTHONPATH) that sets DATABASES["default"]["NAME"] = "nrgift_p8_copy"
# e2e (server running):
.venv/Scripts/python -m pytest tests/e2e -m mobile
```

### ui-verifier (360 / 390 / 768 / 1280: no horizontal scroll, taps ≥ 44 px, no console errors)
1. Staff login → `/portal/`: cards show counts; tap "To confirm" → `/portal/orders/?f=to_confirm`.
2. Open a New C order → Confirm → status Confirmed, success message, sticky bar now "Out for delivery" (express).
3. `/portal/deliveries/` → "Out for delivery" → card shows "Collect € X & deliver" → cash → order Delivered; Home "To collect" drops.
4. Standard order → Ship without tracking → error; with BRT + number → Shipped; `/it/ordine/<n>/` (customer grant) shows the tracking link.
5. Pickup order → Ready → Deliver with a wrong PIN → message; right PIN → Delivered.
6. Order with a cancel request → Decline (reason) → banner gone; another → Approve → Cancelled.
7. "+" → Counter sale → add two items → total updates → Complete → done page → Receipt prints at 360.
8. "+" → Record payment → pick an order → pay part → balance updates; reload and resubmit the old form → "order changed" message.
9. Owner login: the detail shows cost / profit and owner actions; Switch to pay-later asks for the password; money panel → Refund cash on a Cancelling order → Cancelled.
10. Staff: no profit, no money link, owner URLs → 403 page.
11. Build B: Customers → filter Verified → detail → Remove Verified (re-auth) → history row; Activity log shows it; label create → Print PDF → Void.

**Lighthouse mobile** (perf ≥ 85, a11y ≥ 90, logged in as in plan-004): `/portal/`, `/portal/orders/`, `/portal/orders/<n>/`, `/portal/deliveries/`, `/portal/counter-sale/`; B: `/portal/customers/`, `/portal/activity-log/`.

## 12. What the owner must provide
- **Build A:** nothing new. Recommended: every staff member links Telegram (`/portal/telegram/`).
- **Build B (Sendcloud).** Add these keys to `.env` and `.env.example` yourself (Claude does not edit them). An empty value means Sendcloud is off:

| Key | Meaning |
|---|---|
| `SENDCLOUD_PUBLIC_KEY`, `SENDCLOUD_SECRET_KEY` | API integration keys |
| `SENDCLOUD_SHIPPING_OPTION_CODE` | the v3 shipping option code used for Standard labels, e.g. `brt:standard` (was `SENDCLOUD_SHIPPING_METHOD_ID` before the v3 change) |
| `SENDCLOUD_SENDER_ADDRESS_ID` | required for v3 labels; the shop's sender address id in Sendcloud |
| `SENDCLOUD_WEBHOOK_SECRET` | only if Sendcloud signs with a separate secret (verify); default = secret key |

- Register the webhook URL `https://nrgiftshop.it/fulfilment/sendcloud/webhook/` in the Sendcloud panel.
- Answers to Q1–Q11.

## 13. Notes, doc drift, and scout facts corrected
1. **No double new-order alert** (the scout's suspicion is wrong). Option C alerts only from `submit_checkout` (`checkout.py:64-65`); option A only on `auto_confirmed` (`emails.py:173-181`); option B gets the deposit alert instead. Both A and C calls use the same dedupe key `order-<pk>-alert-<uid>`, so at most one row per user even if both ran. No fix needed; T14 locks it.
2. `low_stock` / `low_stock_count` are defined in `apps/stock/selectors/stock.py:387-395`; `alerts.py` only re-exports them. Import from `alerts`.
3. `apps/orders/owner_selectors.py` (`owner_order_view`) already exists. plan-008 extends it rather than adding a new cost reader.
4. `grant_verified` takes no reason, and `revoke_verified` checks neither owner nor customer role. The orders wrappers (`owner_revoke_verified` in A1, `owner_grant_verified` in B3) add both checks; `reason` is added to `grant_verified` in B3 and the revoke wrapper logs its own reason row.
5. plan-004 promised `describe_stock_activity()`. It was never built and is dropped: the Activity log uses `apps/portal/activity/labels.py`.
6. ROADMAP lists "Telegram alerts (new order, needs review)" for plan-008. Both already fire (plan-005 / 006). plan-008 adds portal links and the carrier-problem alert.
7. BRD 04 bottom bar has "Reports", which waits for plan-014 (Q9).
8. data-model §8: `Shipment` gains `label_pending`, `external_ref`, carrier and status columns; `SendcloudWebhookEvent` gets `event_key` = body sha256 and `event_at`; `fulfilment` gets its own layer. A5 / B6 update the doc.
9. process-flows §7: "Staff approves" → approves or declines. A5 updates it.
10. plan-011: migration `0007` → `0008`; the sorry-coupon button moves to plan-011's build (owner-only).

## Review amendments
Independent adversarial review (CLAUDE.md §6): **approve with amendments**, all folded in. Six v1.0 claims were found false and are corrected: (1) §10 R2 "re-auth loses a POST / `allow_get=True` so the POST comes fresh" (see R2); (2) T08 "another actor's key → refused" (impossible with the key `store:{actor.pk}:{key}`; case dropped); (3) S02 "staff code paths never import `owner_selectors`" (the shared Home and detail views must; protection is role branches plus sentinel tests); (4) §5 "A4 depends on A1" (A2 is also needed, and F14 needs edits in files no package owned); (5) A1 "`can_request_cancel` false once closed" (already true, `customer_selectors.py:202-206`); (6) §2.4 "fixes the private `_SIGNED` import" (only partly: `customer_selectors.py:21` still imports it).

| R | severity | finding (one line) | where folded in |
|---|---|---|---|
| R1 | blocker | Money-panel forms (credit, manual refund, reversal, and the PayPal refund form) have no double-submit guard; append-only rows stay wrong forever | F16, S04, §2.4 "Money-panel guards", §6 `MoneyFormKey`, §7 money panel, §9, §5 A1 / A4, T15, T17, T43, R11 |
| R2 | major | Plan claim about allauth re-auth is false: a stale POST is replayed after the password, and `allow_get=True` skips re-auth on GET | Library facts, S05, §2.3 intro, §7 `order_owner_action`, §8, §9, §10 R2, T35 |
| R3 | major | Counter sale: total not sent by the UI, quote before key lookup, weak customer check, impossible other-actor test | F12, §2.4 counter sale, §7 `counter_sale`, §9, T08, T08b, T42 |
| R4 | major | Cancel request stays "open" forever after cancel, expiry, reject, ship, abort | F10, §2.4 `start_cancel` + "Request lifecycle", §6 `ord_cancel_open`, §2.3, T10, T10b, T11 |
| R5 | major | Manual refund / reversal have no status or in-flight limits | F16, §2.3 overpaid note, §2.4 "Money-panel limits", T17, T43 |
| R6 | major | Work packages not buildable: gap asserts in A1, A3 / A4 cross-reverse, A4 needs A2, shared files unowned | §2.9, §5 intro, A0 stubs, A1, A4, A5, order line, T13 |
| R7 | minor | `ship_order` inserts before the status check (500 on double tap); Q6 enforced only in fulfilment | §2.4 hooks, §2.5 steps 6–7, T19, T21 |
| R8 | minor | Buttons shown that services refuse (in flight, D1, overpaid, Collect on Confirmed) | §2.3 matrix + overpaid note, §2.4 `actions.py`, T06, T40, T37b |
| R9 | minor | After cash collect the customer can still pay by PayPal | F06, §2.4 "Void attempts", §9, T18 |
| R10 | minor | Owner cancel of a paid order / refused-deposit outcome has no re-auth; `/act/` dispatch and `expected_balance` not stated | S05, §2.3 intro and rows, §7, T35, T07 |
| R11 | minor | Q3 default relies on B3's Remove Verified | F15, §2.3 `remove_verified`, §2.6, Q3, §5 A1 / B3, T19 |
| R12 | minor | Build B: voided-shipment webhook 500, rate limit, purge column, tracking regex, lock order, privacy, manual shipment status, Verified reasons | F18, F19, F22, S07, §2.5 (webhooks, ticks, privacy, manual status), §7 webhook, §9, T52, T54, T56, T59 |
| R13 | minor | No mails for cash / manual money; unclear Ship / Ready while a cancel request is open | §2.7, Q10, Q11, F10, T37b, T43b |
| R14 | nits | `owner_costs()`, DB copy commands, e2e seeding, sticky bar padding, `portal/urls.py` splicing | §2.4 `owner_costs`, §11 Commands, T47, §8 order detail, §5 A0 |

## Change log
- 2026-12-17 v1.0: first version (architect). Next step: independent adversarial review (CLAUDE.md §6), then owner answers Q1–Q9.
- 2026-12-17 v1.1 — independent adversarial review: R1–R14 folded in (R1 money-panel double-submit keys, R2 allauth re-auth replay, R3 counter expected_total + key before quote, R4 cancel-request lifecycle, R5 manual refund limits, R6 WP buildability); Q10–Q11 added.
- 2026-12-17: owner approved v1.1 with every Q1–Q11 default. Build A starts (A0 → A1 → A2 → A3 ∥ A4 → A5).
- 2026-12-17 Build A built: A0 portal wiring, A1 orders domain (cancel-request outcome, `MoneyFormKey`, actions, portal selectors, ledger and counter guards; migration orders 0007), A2 `fulfilment` app (`Shipment`, manual tracking, carriers; migration fulfilment 0001), A3 orders pages, A4 sales pages + money panel, A5 docs. Order numbers match `NR-\d{4}-\d{6,}` (the sequence is never reset).
- 2026-12-17 review fix round 1 (reviewer + security-auditor): `late` manual refund only on expired / rejected / cancelled orders (owner decision taken by Claude: follow PayPal); credit and deliver refuse a PayPal payment in flight; reset-PIN moved into `lifecycle.reset_pin(expected_pin_version)`; `expected_status` / `expected_paid` guards on owner actions; owner activity block; retrack idempotent; M1 abandoned re-auth POST replay → signed form age (`apps/portal/orders/formage.py`); counter customer link needs a fresh password; 303 after POST; deliveries skip open cancel requests; P8-1 (staff counter console error) fixed.
- 2026-12-17 review fix round 2: a form issued before the session's latest password is refused (closes the 15-minute replay window); owner `/act/` always expects paid 0; clear-review guard uses the latest `review_flagged` event id; counter replay reported by the service and shown, done page shows the method; retrack shipment id required, no-op message; activity actor falls back to email; bulk refusals name each order. Re-review found no blocker; remaining lows are in `.x/.ai-suggest-me/plan-008-followups.md` (shop settings / team pages lack the form-age token, outside this plan).
- 2026-12-17 Build B B4 pages by id (ids grow with time), so the planned (at, id) index was dropped.
- 2026-12-17 Build B part 2 started. B1 checked the Sendcloud API against sendcloud.dev and context7. Changes to this plan:
  - **API v3, not v2.** API v2 entered maintenance mode in April 2026: accounts created after 13 April 2026 can no longer create parcels with v2. The adapter uses v3:
    - `POST /api/v3/shipments/announce`;
    - `GET /api/v3/shipments?ids=` or `?external_reference_id=`;
    - `GET /api/v3/parcels/{id}/documents/label`;
    - `POST /api/v3/shipments/{shipment id}/cancel`.
  - **Shipping option.** v3 takes a string shipping option code (for example `brt:standard`), not an integer method id. So the §12 key `SENDCLOUD_SHIPPING_METHOD_ID` becomes **`SENDCLOUD_SHIPPING_OPTION_CODE`**.
  - **Sender address.** v3 needs a sender address, so `SENDCLOUD_SENDER_ADDRESS_ID` is required. Sendcloud counts as configured only when the public key, the secret key, the option code and the sender address id are all set.
  - **Webhook.** Unchanged between v2 and v3: header `Sendcloud-Signature`, hex HMAC-SHA256 of the raw body, signed with the Webhook Signature Key if one is set, otherwise the secret key.
    - Updates are ordered by `carrier_status_change_timestamp` (Unix ms), falling back to `timestamp`. Sendcloud says not to order by `timestamp` alone.
    - Rate limiting applies to failed signatures only (S07), unlike the PayPal view, which counts every request.
  - **Status ids.** Only some numeric ids are confirmed: 3, 4, 5, 6 (in transit), 11 (delivered), 1000 (ready to send), 1002 (announcement failed → problem), 2000 (cancelled → voided while the label is not yet used, otherwise problem).
    - Every other id is neutral: its code and text are stored, the shipment status does not change and no alert is sent.
    - The full list is confirmed with real keys in M2.
  - **Privacy section.** The fulfilment privacy section takes rank 15 (between orders 10 and payments 20).
- 2026-12-18 **Build B part 2 built** (B1 Sendcloud adapter, B2 fulfilment labels + webhook + purge + privacy + checks, B5 portal label UI + "Carrier delivered" filter, B6 i18n + docs `docs/ops/sendcloud.md`).
  - **Review.** Reviewer and security-auditor ran on B1+B2 and on B5. No blocker, critical or high finding. Two fix rounds:
    - **Round 1 (backend):**
      - shipping with a label moves the shipment to `in_transit`, so a later Sendcloud "cancelled" becomes `problem` + alert instead of stranding a Shipped order;
      - `void_label` accepts `problem` and re-checks the order after the HTTP call;
      - the orphan tick turns a refused cancel into `problem`;
      - "Check again" keeps a label pending for its first 10 minutes;
      - found parcels must match our reference and must not be failed or cancelled;
      - new column `Shipment.sendcloud_shipment_id` (in 0002), so a cancel is one call; a lookup miss is no longer "already gone";
      - the label PDF is capped at 5 MB and refused after retention (shared rule with the purge);
      - `void_reason` keeps no Sendcloud text;
      - sender address id must be a positive integer;
      - erasure fails loudly on storage errors.
    - **Round 1, webhook change:** when `carrier_status_change_timestamp` is null, the status and `carrier_status_at` stay unchanged and only a missing tracking number is filled in. The `timestamp` fallback mentioned above is kept only for the stored `event_at`.
    - **Round 2 (portal and hardening):**
      - no dead sticky Ship button for pending or problem labels;
      - row Deliver only for Shipped, balance 0, not in review;
      - Void / Check again hidden on the viewer's own order;
      - Print shown only while the PDF route answers;
      - query budgets kept;
      - a Shipped standard order with no live shipment can get a tracking number by hand (`retrack` with `expected_shipment_id=0`);
      - `/portal/media/` refuses `fulfilment/labels/`;
      - the PDF response sends `Content-Security-Policy: sandbox`;
      - erasure blanks staff void reasons;
      - a pending label is abandoned when Sendcloud is switched off.
  - **Not done.** The live Sendcloud test (M2) and the full status-id list wait for the owner's keys.
- 2026-12-17 query budgets over plan: owner confirm page 11 (plan ≤ 8), counter quote 13 (plan ≤ 6); accepted for now, noted in follow-ups. Last checks: full suite 5614 passed, 1 skipped, 1 failed (`test_env_example_lists_every_settings_key`, owner's `.env.example` keys); e2e plan-008 set 12 passed; Lighthouse mobile a11y 100 on every ops page, perf 96–98 on an idle machine.
