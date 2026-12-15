# Plan 006 — PayPal integration (security-first)
Status: planned (v2.1, after adversarial review, aligned with plan-005 v2) · Created: 2026-12-09 · Requirement: [BRD 02 §1, §2, §4, §5](../BRD/02-orders-payments.md), [07 §2](../BRD/07-customer-accounts.md), [09 §5](../BRD/09-returns.md), [12 §2–4](../BRD/12-coupons.md) · Decisions: [0004](../decisions/0004-payments-ledger.md), [0006](../decisions/0006-paypal-verification-gate.md) · Base design: `web-demo-templates/paypal.html`

> **The one non-negotiable goal:** no person, browser, staff member or forged request can mark an order paid or confirmed, or add a PayPal payment, unless PayPal itself confirms (server to server) that real money was captured to **our merchant account, in EUR, for that order**. Money that PayPal did capture is **never lost**: it is always recorded, and when anything does not fit it goes to the owner for review instead of auto-confirming.

## Goal and acceptance criteria

### Functional
| # | Criterion |
|---|---|
| F1 | **Option A (full):** the customer pays the full order total with PayPal (account, card, "Paga in 3 rate"). After a verified capture the order is **Paid** and **auto-confirmed**. |
| F2 | **Option B (deposit):** the customer pays the frozen deposit with PayPal. After a verified capture the order is **Partly paid** and stays New: **staff confirm it** (never auto-confirmed, 2026-12-12). |
| F3 | **Pay balance:** from the order tracking page or My orders, the customer pays the current balance with PayPal, any number of times until the balance is 0. |
| F4 | **Cancel / decline:** popup closed → nothing changes. `INSTRUMENT_DECLINED` → the SDK restarts so another funding source can be picked. |
| F5 | **Browser closed after approval:** the reconcile job (every 10 min) captures and records it. The customer gets the email. |
| F6 | **Refund (owner only, portal):** full or partial, never more than refundable. It cannot be sent twice. Refunds made in the PayPal dashboard are recorded via webhook. |
| F7 | **Reversal / chargeback:** a reversal row is added, the balance goes up, the order is flagged, and **delivery is blocked**. A dispute won by the seller (reinstatement) puts it back. |
| F8 | PayPal fee and net are stored per capture. |
| F9 | **Collect & deliver with PayPal** (owner-approved 2026-12-09): the portal shows a **QR code / link to the customer's "Pay balance" page**. The QR carries a **short-lived pay-only token** (15 min, balance payment only, no order details beyond the amount), not the 30-day tracking token. The customer pays on their own phone. The portal waits for the verified capture, then the Deliver button turns on. Staff cannot type a PayPal payment. |

### Security (no bypass): every item has an automated test
| # | Invariant |
|---|---|
| S1 | **No client-controlled payment state.** No endpoint, form or query string accepts an order status, amount, payment status or capture id from the browser. Success or redirect URLs change nothing. |
| S2 | **Single gate.** PayPal money enters the ledger only through `record_verified_capture()`. It is called only by the capture endpoint, the webhook handler and the reconcile job, always with data **re-fetched from the PayPal API**. (The webhook never captures. Only the capture endpoint and reconcile call PayPal's capture.) |
| S3 | **Authenticity check. If it fails, no row is written:** re-fetched capture `status == COMPLETED` · exactly one purchase unit · `payee.merchant_id == PAYPAL_MERCHANT_ID` · `currency_code == "EUR"` · `custom_id` = a known attempt's `public_id` · the PayPal order id matches that attempt · `gross_amount == amount`. Failure → event logged, owner alerted. |
| S4 | **Business-fit check. If it fails, the row IS written (real money) but needs review:** attempt voided or expired · amount ≠ attempt amount (exact `Decimal` from string, quantized 0.01) · order cancelled, cancelling, expired, rejected or delivery refused · balance would go negative (overpaid). Result: ledger row + `order.needs_review = True` with the reason. **Never auto-confirmed.** |
| S5 | **Amount fixed by the server** at attempt creation from the frozen order (offers and coupons already applied by plan-005). Sent to PayPal as a single `amount` with no item breakdown, so rounding can never cause a mismatch. The browser never sends a price. `order.total` is frozen at placement for everyone (plan-005 O2). Corrections are owner credits only. |
| S6 | **Idempotent and race-safe.** Unique: `PaymentAttempt.paypal_order_id`, `Payment.paypal_capture_id` **where kind = payment** (partial index), `Payment.paypal_refund_id`, `Payment.paypal_event_key` (reversals and reinstatements), `RefundAttempt.request_id`, `PayPalWebhookEvent.event_id`. All writes run in `transaction.atomic()` + `select_for_update()` on the order. `PayPal-Request-Id = uuid5(attempt.public_id, "create"/"capture")`, so retries reuse it. `ORDER_ALREADY_CAPTURED` → `get_order` → record. |
| S7 | **Webhooks are verified and never trusted.** Cheap checks first: all PayPal headers present, transmission time within ±5 min, body ≤ 64 KB, rate limit. Then signature verification via `verify-webhook-signature` with the **raw body bytes**. Invalid → 400, nothing stored except a counter. Valid → event stored, deduped by `event_id`, the resource **re-fetched**, then the gate. Unknown `custom_id` or another merchant → ignored and logged. |
| S8 | **Staff cannot create PayPal money.** Manual "Record payment" only allows cash / card terminal / bank transfer. DB `CHECK`: `method = 'paypal'` ⇒ a PayPal id is present **and** `recorded_by IS NULL`. Refunds keep the owner in `initiated_by`. |
| S9 | **Ledger is append-only.** No update or delete in code (`save()` refuses updates), in admin (read-only) or via the API. Corrections are reversal or credit rows by the owner, and they are logged. |
| S10 | **Status changes only through domain services** (`confirm`, `deliver`, `cancel`, `expire`) that read the ledger. Auto-confirm rule (plan-005 transition table): **verified PayPal money ≥ the frozen order `total`** (a full payment, > 0). A deposit never auto-confirms. Credits and staff money never count. The order must still be New with no review flag. It never looks at the attempt's purpose. |
| S11 | **Delivered requires balance = 0**, re-checked inside the locked transaction. A reversal after delivery flags the order. |
| S12 | **Ownership.** A customer may only create or capture attempts for their own order. A guest needs the order's access token (hashed, **expires 30 days after delivery**). Anything else → 404. CSRF on create and capture. Rate limit per IP and per order. A session can **void only `created` attempts**, never approved or pending ones. |
| S13 | **Secrets and environment.** Secret and webhook id only in server env. Startup check: `PAYPAL_MODE` matches the API base **and** the client id used in templates. The token cache is keyed by client id. A rotation runbook exists. |
| S14 | **No fake-pay code path.** No simulate button, flag or setting. The demo `paypalFlow()` is deleted. Tests mock PayPal at the HTTP layer. |
| S15 | **Expiry never kills a live payment.** `expire_unpaid` skips orders with an `approved` or `pending` attempt. `attempt.expires_at ≤ order.expires_at`. For balance attempts on confirmed orders (no `order.expires_at`) the attempt expires after 60 min. A void is done under the same order lock that the capture endpoint takes before calling PayPal. |
| S16 | **Refunds can never double.** A `RefundAttempt` (request id stored **before** the call, amount, status) is created under a lock on the capture. `refundable = captured − completed refunds − pending refund attempts`. A refund row is written only from a re-fetched refund whose parent capture is ours. |
| S17 | **Return and cancel refunds do not re-open a balance.** A refund for a return or cancellation is written in the same transaction as an **order credit** of the same amount, so the amount due goes down. A refund without a credit is only for correcting an overpayment. |
| S18 | **Review actions are owner-only.** "Accept & confirm" on *needs review* only clears the flag. It never writes money. |
| S19 | **Audit and alerts.** Every attempt, PayPal call (redacted), webhook, check failure, refund, reversal, credit and review action is logged. The owner gets an email for: authenticity failure, signature-failure spike, reversal or dispute, needs review, a **daily summary of staff-recorded cash / card / bank payments per user**, and **reconcile not run for 30 min** (dead-man alert). |
| S20 | **PII.** Raw webhook bodies and PayPal responses are purged or redacted after 90 days. Logs never contain payer email, address or name (tested). |

## Approach (and rejected alternatives)
1. Checkout creates our **Order** (plan-005): amount due frozen, stock reserved, `expires_at = now + 30 min` for unpaid online options.
2. `createOrder` (SDK) → **our** API with `{order_number, purpose}`. The server takes the order lock, computes the amount, creates a `PaymentAttempt`, and calls `POST /v2/checkout/orders` (`intent: CAPTURE`, `amount` EUR, `custom_id = attempt.public_id`, `invoice_id = <order no>-<seq>`, `PayPal-Request-Id`). It returns only the PayPal order id.
3. `onApprove` → our capture endpoint. Under the order lock it checks the attempt is not voided or expired, then calls `POST /v2/checkout/orders/{id}/capture` → `record_verified_capture()` (S3 → S4 → ledger → `on_payment_recorded()`).
4. `PENDING` → no row yet. The attempt stays pending, and the webhook or reconcile finishes it. Declined → the SDK restarts.
5. **Webhook** events: `PAYMENT.CAPTURE.COMPLETED / PENDING / DENIED / REFUNDED / REVERSED`, the reinstatement event, and `CUSTOMER.DISPUTE.CREATED` (flag only, no money change). Exact names are checked against the PayPal event list at build time.
6. **Reconcile job** (every 10 min): re-fetch attempts that are approved, pending or older than 5 min → capture the approved ones, record the completed ones, expire the stale ones (S15), and process refund attempts left pending.

**Rejected:** client-side capture (the browser would be the source of truth) · intent AUTHORIZE for deposit + balance (authorizations expire, and the balance can be weeks later) · capturing from the `CHECKOUT.ORDER.APPROVED` webhook (a third capture path; reconcile already covers it) · a server-side PayPal SDK (a thin client over ~8 calls is easier to audit and mock).

## Work packages (non-overlapping files)
Depends on **plan-005 v2** (Order, ledger, transition table, hook registry). plan-006 **registers handlers** (`on_payment_recorded`, `has_payment_in_flight`, `on_reversal` → revoke Verified) and does not edit plan-005 files. Its migration widens plan-005's `method` CHECK to allow `paypal` with the S8 rules.

| WP | Owner files | Content |
|---|---|---|
| **WP1 PayPal client** | `payments/paypal/client.py`, `errors.py`, `settings_check.py` | Token cache (keyed by client id), `create_order`, `get_order`, `capture_order`, `get_capture`, `refund_capture`, `get_refund`, `verify_webhook_signature(raw_body, headers)`. Timeouts, retry on 5xx and timeout with the same request id, redaction, S13 checks. |
| **WP2 Models & migrations** | `payments/models.py`, `payments/migrations/*`, `payments/admin.py` | `PaymentAttempt`, `RefundAttempt`, `PayPalWebhookEvent`, `OrderCredit` (or in `orders/` if plan-005 owns it), Payment fields, constraints (S6, S8), read-only admin (S9). |
| **WP3 Services: the gate** | `payments/services/paypal.py`, `payments/hooks.py` (handlers registered in plan-005's registry) | `create_attempt`, `capture_attempt`, **`record_verified_capture`** (S3 + S4), `start_refund` / `record_verified_refund` (S16, S17), `record_reversal` / `record_reinstatement`, `reconcile()`. |
| **WP4 API** | `payments/api.py`, `payments/urls.py`, `payments/throttles.py` | Create attempt, capture, webhook (S7). DRF per D0001. |
| **WP5 Storefront UI** | `templates/checkout/paypal_buttons.html`, `static/js/paypal-checkout.js`, `templates/orders/pay_balance.html` | SDK buttons for full / deposit / balance, all UI states. Thank-you page reads status from the server. **Delete the demo `paypalFlow()`.** |
| **WP6 Portal** | `portal/views/payments.py`, `portal/templates/portal/payments/*` | Owner refund form (refundable shown, refund reason: return / cancel / overpayment correction → credit or not), *Needs review* list (owner actions), **Collect with PayPal QR** waiting screen (F9), fee and net on the order. |
| **WP7 Jobs, alerts, ops** | `payments/tick.py` (reconcile registered into plan-005's `shop_tick`, no separate cron), `payments/management/commands/paypal_purge.py`, `payments/alerts.py`, `docs/ops/paypal.md` | Reconcile + expiry, PII purge, alerts (S19), cron / systemd example, **secret and webhook rotation runbook**, sandbox → live switch steps. |
| **WP8 Security tests** | `payments/tests/*`, `payments/tests/fixtures/paypal/*.json` | T01–T36 below. The concurrency tests run on **PostgreSQL** (`TransactionTestCase` + threads). |

## Data / migrations
```text
PaymentAttempt
  public_id (UUID, unique → custom_id) · order (FK PROTECT) · purpose full|deposit|balance
  amount (Decimal 10,2 > 0) · currency 'EUR' · seq (per order, for invoice_id)
  paypal_order_id (unique, null) · status created|approved|pending|captured|declined|voided|expired
  created_by_user (null) / session hash · created_at · expires_at (≤ order.expires_at)
  last_paypal_status · last_checked_at
  Partial unique: one open (created|approved|pending) attempt per order

Payment  (ledger, D0004)
  kind: payment | refund | reversal | reinstatement
  method: paypal | cash | card_terminal | bank_transfer
  amount (> 0) · attempt (FK null) · related_capture (FK self, null; for refund/reversal/reinstatement)
  paypal_capture_id  (unique WHERE kind='payment')
  paypal_refund_id   (unique, null)
  paypal_event_key   (unique, null; reversal / reinstatement idempotency)
  paypal_fee, paypal_net (null) · verified_at · recorded_by (staff, null) · initiated_by (owner, null)
  CHECK method='paypal' ⇒ recorded_by IS NULL AND (paypal_capture_id OR paypal_refund_id OR paypal_event_key) IS NOT NULL
  CHECK method<>'paypal' ⇒ all paypal_* ids IS NULL
  Append-only

RefundAttempt
  request_id (UUID unique, saved before the call) · capture (FK Payment) · amount · reason return|cancel|correction
  status pending|completed|failed · paypal_refund_id (null) · initiated_by (owner) · created_at

OrderCredit  (lowers the amount due; append-only, owner or return/cancel service only)
  order · amount (> 0) · reason · refund_attempt (FK null) · created_by · created_at

PayPalWebhookEvent
  event_id (unique) · event_type · resource_id · raw_body (bytes as received) · headers (json)
  received_at · processed_at · result ok|ignored|auth_fail|needs_review|error · error_text · purge_after

Balance (computed, never stored):
  amount_due = order.total − Σ credits
  paid       = Σ payment − Σ refund − Σ reversal + Σ reinstatement
  balance    = amount_due − paid        (negative = overpaid → needs review)
```
Additive migrations, empty DB, no data migration. **D0004 is updated** with credits and the new balance formula.

## API contract
| Method & path | Auth | Request | Response |
|---|---|---|---|
| `POST /api/paypal/attempts/` | Session + CSRF, order owner (user or valid guest token) | `{ "order_number", "purpose": "full"\|"deposit"\|"balance" }`. Unknown fields → 400. | `201 { "paypal_order_id" }` · `404` · `409` (nothing due, option not allowed for the account level, order expired / cancelled / needs review) |
| `POST /api/paypal/attempts/<paypal_order_id>/capture/` | Same, the attempt belongs to that order | body ignored | `200 { "result": "paid"\|"partly_paid"\|"pending"\|"review", "order_number", "balance_due" }` · `402 { "restart": true }` · `409` voided / expired |
| `POST /api/paypal/webhook/` | PayPal signature (CSRF-exempt) | raw event | `200` · `400` |
| `POST /portal/orders/<id>/refunds/` | Owner, CSRF | `capture`, `amount ≤ refundable`, `reason` | redirect. A row is written only from a verified refund (S16). |
| `GET /portal/orders/<id>/collect-paypal/` | Staff | — | QR + link to the customer's pay-balance page. Polls the order status (F9). |

Purpose rules: `full` only while nothing is paid · `deposit` only for option B while nothing is paid (amount = `deposit_amount`) · `balance` = balance at that moment (> 0) · a new attempt voids the previous **created** attempt. If an approved or pending one exists → 409 "payment in progress".

## UI (pages, states)
- **Checkout:** after the order is created, the PayPal buttons replace "Conferma ordine". The deposit shows "Paghi ora € X · alla consegna € Y".
- **States:** loading → popup → cancelled (message) / declined (restart) / pending ("Pagamento in verifica, ti scriveremo") / paid (thank-you page reads the server status).
- **Tracking / My orders:** "Paga il saldo € X" while balance > 0. "Pagamento in corso" while an attempt is approved or pending.
- **Portal order:** ledger with badges (PayPal ✔ verified / Staff + name / Credit), fee and net, owner Refund (with reason), red *Needs review* banner, **Collect with PayPal** QR screen.

## Risks
| Risk | Mitigation |
|---|---|
| Signature fails because the body was re-serialised | Post back the `request.body` bytes untouched. Sandbox test with a real event. |
| Crash between PayPal capture and our write | Reconcile re-fetches. `ORDER_ALREADY_CAPTURED` → `get_order` → record. |
| Overpayment (customer pays a balance while staff record cash) | Recorded, *Overpaid* → owner refunds with reason "correction". |
| A staff member records fake cash and delivers | Not a PayPal bypass, but it is a money risk → daily per-user staff payment summary to the owner (S19), activity log, owner-only reversals. |
| `invoice_id` must be unique | `<order no>-<seq>`, never reused |
| PayPal outage | Friendly error. The order stays reserved until expiry. Reconcile catches up. |
| Event names or field details differ | Checked with context7 / PayPal docs and sandbox at build time |

## Verification
**Automated:** `ruff check . && pytest payments orders -q`. Concurrency tests run on PostgreSQL.

| Test | Proves |
|---|---|
| T01 amount in the create body → 400 · T02 another customer's order / no token / expired token → 404 | S1, S5, S12 |
| T03 wrong merchant id · T04 USD · T05 unknown `custom_id` · T06 two purchase units → **no row**, alert | S3 |
| T07 amount ≠ attempt (real money, right merchant) → row + needs review, **not confirmed** | S4 |
| T08 capture twice → one row · T09 capture + webhook + reconcile in parallel threads (Postgres) → one row | S6 |
| T10 capture 5xx then retry → same request id, one row · T11 `ORDER_ALREADY_CAPTURED` → recorded | S6 |
| T12 webhook bad signature → 400, no row · T13 same event twice → no-op · T14 stale transmission time / missing headers → 400 without an outbound call | S7 |
| T15 valid webhook with an altered amount in the payload → the re-fetched amount is used · T16 event for another merchant → ignored | S7 |
| T17 capture PENDING → not confirmed. Then COMPLETED webhook → confirmed. | S3, S10 |
| T18 staff record payment with method paypal → form error. ORM insert → IntegrityError. | S8 |
| T19 update / delete a Payment → refused. Admin has no add / change / delete. | S9 |
| T20 staff refund → 403 · refund above refundable → refused · T21 two refund POSTs at once → one PayPal call · T22 refund PENDING then retry → refused until resolved | S16 |
| T23 dashboard refund via webhook → recorded once, parent capture checked | S16 |
| T24 reversal of a recorded capture → reversal row (no IntegrityError), balance > 0, `deliver()` refused · T25 reinstatement → balance back | S6, S11, F7 |
| T26 partial return refund → credit + refund, balance stays 0, **no "Pay balance" button** | S17 |
| T27 `deliver()` with balance > 0 → refused · overpaid order → needs review | S11, S4 |
| T28 GET thank-you / success URL with any params → no change | S1 |
| T29 capture on a voided or expired attempt → 409, PayPal not called. A capture that still arrives (race) → row + needs review. | S4, S15 |
| T30 void racing an in-flight capture · cancel racing a capture → never a lost or auto-confirmed payment | S4, S15 |
| T31 expiry job skips an order with an approved or pending attempt | S15 |
| T32 Guest uses option B / non-Verified customer uses option C → 409 | BRD 07 §2 |
| T33 staff "Accept & confirm" a review → 403. Owner → flag cleared, no ledger row. | S18 |
| T34 `PAYPAL_MODE` / API base / template client-id mismatch → startup error | S13 |
| T35 logs and stored responses contain no payer email, name or address · purge command removes raw bodies older than 90 days | S20 |
| T36 happy paths: A · B + balance · Collect with PayPal QR · partial and full refunds | F1–F9 |

T-extra (cheap, not proof): CI grep that there is no JS `capture()` call and no "simulate" / "fake" payment code (S14).

**Manual sandbox run** (`.x/.test/plan-006-sandbox.md`): A full · B deposit + balance from My orders · close the browser after approval → captured by reconcile within 10 min · card decline → restart · partial refund in the portal + the rest in the PayPal dashboard · resend an old webhook → no duplicate · change the amount in devtools → no effect · Collect with PayPal QR at delivery.

**Review gate:** `security-auditor` + `reviewer` on WP1–WP7 before this plan is marked done.

## Change log
- v2.1 (2026-12-09): aligned with plan-005 v2. The confirm rule counts verified PayPal money only, terminal states go to review, the total stays frozen (credits only), the QR uses a pay-only token, balance-attempt expiry is set, the hook registry replaces file edits, and the shared `shop_tick` job is used.
- v2 (2026-12-09): after adversarial architect review. Changes:
  - S3 split into authenticity vs business fit (no lost money).
  - Partial unique capture id plus reversal / reinstatement keys.
  - Refund attempts, so a refund cannot double.
  - Order credits for return and cancel refunds.
  - Expiry guard.
  - Staff PayPal collection only through the customer's own verified payment (QR).
  - Webhook hardening, PII purge, rotation runbook, dead-man alert.
  - Dropped server capture on the APPROVED webhook.
  - Tests T01–T36.


## v2.2 alignment note (2026-12-13, from the plan-005 review; overrides the text above)
- plan-005 owns every `orders` table and CHECK (`Payment` with all PayPal columns, `OrderCredit`); plan-006 adds **no column or CHECK to `orders`**. Its own tables (`PaymentAttempt`, `RefundAttempt`, `PayPalWebhookEvent`) live in the app `payments`, above `orders`. Upward links are reverse FKs owned here (`PaymentAttempt.payment`, `RefundAttempt.credit`).
- `related_capture` is named `related_payment`; `expire_unpaid` is `expire_due`.
- **S10 / F2:** plan-006 has no confirm rule. After each ledger write it calls `on_ledger_changed(order)`; plan-005 `try_auto_confirm` confirms **option A only** when `paypal_net ≥ total`. B and C are never auto-confirmed, even when fully paid.
- **S12 / API:** create and capture return 409 without calling PayPal unless the order is New (A `full`, B `deposit`), or Confirmed / Shipped / Ready (`balance`); `cancelling` is in the 409 list. Plan-006 registers `void_open_attempts` and `has_payment_in_flight` (see plan-005 V16).
- **S17:** a refund's credit is capped at `total − Σ credits` and flags the order instead of failing.
- **S18:** "Accept & confirm" = plan-005 `clear_review`.

## Hand-off notes from plan-005 Build B (2026-12-15)
- After a PayPal capture, call `apps.orders.tokens.set_grant(request.session, order.pk, order.access_token_hash)` again in that request: the first-payment mail rotates the token and ends the payer's grant.
- The slots for the PayPal button are the A/B done page `templates/storefront/checkout/done_waiting.html` and the tracking partial `templates/storefront/orders/_pay_slot.html`.
- The "payment received" mail is still to build.
- `apps.orders.emails.on_event` already handles `auto_confirmed` and `deposit_received`.
