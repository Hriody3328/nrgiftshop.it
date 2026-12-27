# Plan 006 — PayPal integration (security-first)
Status: **v2.3** (v2.2 rewritten on plan-005 as built — Build A `d8c2357`, Build B `24ecf91` — then an independent adversarial review: 2 Blocker, 9 Major, 9 Minor, all folded in as A1–A20). **Built 2026-12-16** (WP1–WP9, defaults used for Q1–Q3; reviewer + security-auditor twice, 2 fix rounds; committed a823d25). Open: the manual sandbox run (`.x/.test/plan-006-sandbox.md`) once sandbox keys are in `.env`. · Created: 2026-12-09 · Updated: 2026-12-15 · Requirement: [BRD 02 §1–§5, §7](../BRD/02-orders-payments.md), [07 §2](../BRD/07-customer-accounts.md), [09 §5](../BRD/09-returns.md) · Decisions: [0001](../decisions/0001-stack-django-templates-htmx.md), [0004](../decisions/0004-payments-ledger.md), [0006](../decisions/0006-paypal-verification-gate.md), [0008](../decisions/0008-solid-coding-principles.md), [0009](../decisions/0009-mobile-first.md) · Base design: `web-demo-templates/paypal.html`

> **The one non-negotiable goal:** no person, browser, staff member or forged request can mark an order paid or confirmed, or add a PayPal payment, unless PayPal itself confirms (server to server) that real money was captured to **our merchant account, in EUR, for that order**. Money that PayPal did capture is **never lost**: it is always recorded or flagged to the owner, and when anything does not fit it goes to the owner for review instead of auto-confirming.

## 0. What plan-005 already gives us (do not rebuild)
Checked against the code on 2026-12-15 (and confirmed by the review). plan-006 builds on these.

| Already built | Where |
|---|---|
| Ledger table `orders.Payment` with every PayPal column (`paypal_capture_id`, `paypal_refund_id`, `paypal_event_key`, `paypal_fee`, `paypal_net`, `verified_at`, `related_payment`), all PayPal CHECKs (`ord_pay_paypal_shape`, `ord_pay_capture_id`, `ord_pay_refund_id`, `ord_pay_paypal_verified`, `ord_pay_reversal_related`) and uniques (`ord_pay_capture_unique` where kind=payment, `ord_pay_refund_unique` across kinds, `ord_pay_event_unique`) | `apps/orders/models.py:344-438`, migrations 0001, 0003 |
| Append-only triggers on `Payment`, `OrderCredit`, `OrderEvent`; `related_payment` trigger (same order, right kind) | `apps/orders/migrations/0002_db_guards.py`, `0003_more_guards.py` |
| Staff can never write a PayPal row (`parse_method`, `_check_row`, DB CHECK) | `apps/orders/services/ledger.py:77, 207-217` |
| Balance: `amount_due = total − Σ credits` · `paid = Σ payment + Σ reinstatement − Σ refund − Σ reversal` · `balance = amount_due − paid`. The selector's `paypal_net` = the same `paid` sum over `method='paypal'` rows (gross amounts). In this plan it is called **"verified PayPal paid"** so it is not confused with the `Payment.paypal_net` fee column. | `apps/orders/selectors.py:94-141` |
| Confirm rules: `try_auto_confirm` (New, option A, no review, verified PayPal paid > 0 and ≥ total) · `receive_deposit` (B, once) · `try_finish_cancel` (paid = 0 and nothing in flight). All run from `on_ledger_changed`. | `apps/orders/transitions.py:255-318` |
| Hook registry: `has_payment_in_flight`, `void_open_attempts(order, reason)` (called by `start_cancel`, expiry, `reject`, `refuse_delivery`, `switch_to_c`), `on_ledger_changed`, `on_delivered`, `on_reversal`, `on_event` | `apps/orders/hooks.py` |
| `flag_review` (alerts owners, Telegram with email fallback) and owner-only `clear_review` (no money, then `try_auto_confirm`) | `apps/orders/services/review.py:23, 45` |
| `expire_due` (one tx per order, `skip_locked`, skips flagged orders and orders with a payment in flight, flags `expired_with_money`) | `apps/orders/services/expiry.py:49` |
| Refund credit formula for owner refunds (absorb overpayment first, cap at `total − Σ credits`, flag when capped) | `apps/orders/services/ledger.py:252-289` |
| Guest access: `can_view`, `set_grant` (24 h session grant), token expires 30 days after any final status; the tracking view shows address and pickup PIN | `apps/orders/tokens.py`, `apps/orders/selectors.py:255-276` |
| Order columns reserved for the QR pay token (`pay_token_hash`, `pay_token_expires_at`, `pay_token_used_at`; unused so far) | `apps/orders/models.py:118-120` |
| Writer stub for PayPal rows (docstring only) | `apps/orders/services/ledger_paypal.py` |
| Go-live gate `ORDERS_CHECKOUT_OPEN` (False), `go_live_gaps()` with placeholder gaps | `apps/orders/gate.py`, `apps/orders/checks.py:31-42` |
| Empty pay slot on tracking; A/B done page says "Payment is not available yet" | `templates/storefront/orders/_pay_slot.html`, `templates/storefront/checkout/done_waiting.html` |
| Rate limiter, tick registry + watchdog (`max_age`), `notify()`, `log_activity()`; ticks run one after another | `apps/core`, `apps/notify`, `apps/audit` |
| Production web server: gunicorn, 3 sync workers, 30 s timeout | `docker/Dockerfile:94-95` |

## Goal and acceptance criteria

### Functional
| # | Criterion |
|---|---|
| F1 | **Option A (full):** on the A done page the customer pays the frozen total with PayPal (account, card, "Paga in 3 rate"). After a verified capture plan-005 auto-confirms the order. |
| F2 | **Option B (deposit):** on the B done page the customer pays the frozen `deposit_amount`. After a verified capture plan-005 runs `receive_deposit` (Partly paid, stays New, **staff confirm it**). |
| F3 | **Pay balance:** from the tracking page a "Paga il saldo € X" link opens the minimal **pay page**, where the customer pays the current balance while the order is **Confirmed, Shipped or Ready** and the balance is > 0, any number of times. |
| F4 | **Cancel / decline:** popup closed → nothing changes, the customer can try again. `INSTRUMENT_DECLINED` → the SDK restarts and the next capture uses a new request id. |
| F5 | **Browser closed after approval, a timeout, or a capture made outside our server:** reconcile finds it and records it (or flags it) within 10 min; the customer gets the email. |
| F6 | **Refund (owner only, portal):** full or partial, never more than refundable, cannot be sent twice; works for Cancelling, Delivery refused, late money on terminal orders and overpayment. Refunds made in the PayPal dashboard are recorded (webhook or daily sweep) and flagged; the owner classifies them. |
| F7 | **Reversal / chargeback:** a reversal row is added, the balance goes up, the order is flagged (delivery blocked), the customer loses Verified. Dispute won by the seller → R7. |
| F8 | PayPal fee and net are stored per capture (`Payment.paypal_fee`, `Payment.paypal_net`). |
| F9 | **Collect & deliver with PayPal:** staff open a QR screen for a Shipped / Ready order with a balance. The QR carries a **15-minute, single-use, pay-only token** that opens the pay page and nothing else. plan-024 adds the same pay page for a held counter sale (`full`, token until the hold ends). The portal screen polls and shows "Paid" after the verified capture; plan-008's Deliver button then turns on. |
| F10 | **Emails:** "Payment received" (IT/EN) for every verified **balance** payment, "Refund issued" for every PayPal refund. The first A payment and the B deposit keep plan-005's mails. No PDF receipt (plan-005 Q2). |
| F11 | **Go-live:** with all PayPal settings present and a recorded passing `paypal_check` for exactly those settings, plan-006's two `go_live_gaps()` placeholders disappear (PayPal check, staff-money daily summary). The plan-008 gap stays. |

### Security (no bypass): every item has an automated test
| # | Invariant |
|---|---|
| S1 | **No client-controlled payment state.** No endpoint, form or query string accepts an order status, amount, payment status or capture id from the browser. Success / redirect URLs change nothing. |
| S2 | **Single gate.** PayPal money enters the ledger only through `apps.orders.services.ledger_paypal`. Only the module `apps.payments.services.gate` imports it (import-linter for other apps; a test for other `payments` modules). Capture, refund, reversal and webhook code call **gate functions**. The gate's input is always a **GET by id** that our server made itself (`get_capture`, `get_refund`); never a browser value, a webhook payload or the capture-call response body. |
| S3 | **Authenticity and routing** (on the re-fetched capture): <br>• `payee.merchant_id ≠ PAYPAL_MERCHANT_ID` → not our money: **no row**, alert, attempt `failed`. <br>• Our merchant, `status ≠ COMPLETED` → no row (pending / declined handling). <br>• Our merchant, COMPLETED, currency ≠ EUR → **no row** (the ledger is EUR-only), order **flagged** (`foreign_currency_capture`, which also stops expiry), attempt `needs_owner`, alert. <br>• Our merchant, COMPLETED, EUR → the attempt is found by `supplementary_data.related_ids.order_id` = `PaymentAttempt.paypal_order_id`; `custom_id` is only a cross-check. No attempt matches either way → **orphan**: no order is known, so no row; owner alert with the capture id. <br>• Amount must parse as a `Decimal` with at most 2 decimals. |
| S4 | **Business fit** (our merchant, EUR, COMPLETED, attempt found). If any check fails, the order is **flagged first** (`flag_review` before the insert), then the row is written, so `on_ledger_changed` can never auto-confirm it: amount ≠ attempt amount · `custom_id` ≠ the attempt's `public_id` · the attempt was `voided` / `expired` / `declined` / `failed` **when the capture was started or found** (status, not wall clock) · the order is not payable for the purpose (cancelling, any terminal status, New for a balance attempt) · the payment would make the balance negative (includes A captured for more than its total). |
| S5 | **Amount fixed by the server** when the attempt is created: `full` = `total`, `deposit` = `deposit_amount`, `balance` = current balance. One `amount`, no item breakdown. The browser never sends a price. |
| S6 | **Idempotent and race-safe.** Uniques: `PaymentAttempt.public_id`, `.paypal_order_id`, `.invoice_id`; one open attempt per order (partial unique); `RefundAttempt.request_id`, `.paypal_refund_id`; `PayPalWebhookEvent.event_id`; plan-005's uniques on `Payment` (reversal rows also carry `paypal_refund_id`, so one PayPal resource can never be written twice). Request ids: create `uuid5(public_id, "create")`; capture `uuid5(public_id, f"capture-{capture_try}")`, where `capture_try` goes up **only after a definite decline** (a timeout retries the same id); refund `RefundAttempt.request_id` saved before the call. `ORDER_ALREADY_CAPTURED` → GET order → gate. |
| S7 | **Webhooks are verified, stored, and processed later.** In the request: cheap checks (all `PAYPAL-*` headers, transmission time ±5 min, body ≤ 256 KB, rate limit per IP), then `verify-webhook-signature` with the **raw body bytes spliced in unchanged** (≤ 10 s; on a PayPal error → 500 so PayPal retries; nothing stored unverified). Valid → insert `PayPalWebhookEvent(status=received)` → 200. A duplicate `event_id` is a no-op only when the stored status is `ok` or `ignored`. Processing runs in a tick task (§Webhook), always by re-fetching. |
| S8 | **Staff cannot create PayPal money** (plan-005: form, service, DB CHECK). The QR flow only lets the customer pay. |
| S9 | **Ledger is append-only** (plan-005 triggers). `payments` admin is read-only. |
| S10 | **No confirm rule in plan-006.** `ledger_paypal` writers fire `on_ledger_changed`; plan-005 decides (A only; B and C never). plan-006 never writes `Order.status`. |
| S11 | **Delivered requires balance = 0** (plan-005). Reversals and disputes flag the order, so `deliver()` is also blocked by the review guard. |
| S12 | **Ownership.** Create / capture only for an order the request may pay: the owning account or a live session grant (`can_view`), or a live **pay grant** from the QR token, for `balance` only (plan-024: also `full` for a counter sale held in New). Anything else → 404. CSRF on create and capture. Rate limits per IP, per order and per session on create, capture and the pay page. There is no void endpoint: a new create voids the previous `created` attempt. |
| S13 | **Secrets and environment.** Secret and webhook id only in server env. The API base is derived from `PAYPAL_MODE`. System checks: mode valid; keys all set or all empty; the fake client refused outside the test settings. `manage.py paypal_check` fetches a token and the webhook record and stores a `PayPalCheck` row (mode, client-id hash, webhook id, ok, at); `go_live_gaps()` accepts it only if it matches the current settings. OAuth token cached **in process memory only** (keyed by mode + client id), never in the DB cache. Rotation runbook in `docs/ops/paypal.md`. |
| S14 | **No fake-pay code path.** No simulate button, flag or setting. The demo `paypalFlow()` stays in `web-demo-templates/`. Tests use the fake client behind the `Protocol`; the HTTP client itself is tested with `unittest.mock` on `requests`. Because the PayPal JS SDK *can* capture from the browser (`actions.order.capture()`), our JS never calls it **and** reconcile detects any capture made that way (S15, A2). |
| S15 | **No HTTP under a DB lock; nothing stays "in flight" forever.** Every PayPal call runs between two short transactions. Every attempt / refund-attempt state change happens under the **Order row lock** (Order first, then that order's attempts and refund attempts — plan-005 V25 step 6). In flight = attempt `capturing` or `pending`, refund attempt `pending`; `has_payment_in_flight` returns True for those, so plan-005 refuses cancel, abort, expiry and cancel-finish. Every in-flight state has an exit with a time limit (§Status table). Whenever an attempt or refund attempt **leaves** an in-flight state, its new status is saved **before** any ledger write, and `on_ledger_changed` fires again under the same lock (handlers are idempotent), so a waiting cancel finishes. |
| S16 | **Refunds can never double.** A `RefundAttempt` (request id saved before the call) is created under the order lock. `refundable(capture) = capture.amount − Σ refund rows − Σ reversal rows on it − Σ pending refund attempts on it`. A refund carries `custom_id = request_id`, so its webhook is matched to our attempt. A repeat call with the same request id happens only inside the idempotency window (A8); after it the attempt becomes `unknown` and the owner is alerted. Refund + reversal rows above the capture amount are written **and** flagged. |
| S17 | **Refunds do not re-open a balance by accident.** The credit is computed in tx 2 with plan-005's owner-refund formula (absorb overpayment first, cap at `total − Σ credits`, flag when capped) and written with the refund row in one transaction. A dashboard refund carries no credit and is flagged until the owner classifies it. |
| S18 | **Review actions are owner-only:** plan-005 `clear_review`, plus owner-only `classify_dashboard_refund`. |
| S19 | **Audit and alerts.** Every attempt, PayPal call (redacted, with PayPal `debug_id`), webhook, check failure, refund, reversal and review is logged. Owner alerts via `notify` (Telegram, email fallback): orphan or foreign capture, more than 5 signature failures per hour, reversal or dispute, needs review, refund failed / unknown, webhook event failed after its last retry, attempt stuck (§Status table), and a **daily summary of staff-recorded cash / card / bank payments per user**. Dead-man: the reconcile and webhook tasks have `max_age = 30 min`, so the core watchdog alerts when they stop. |
| S20 | **PII.** Webhook raw bodies and headers are blanked after 90 days (daily task). Logs and stored PayPal data never contain payer email, name, address or phone (redaction tested). |
| S21 | **CSP stays strict, and PayPal's script never runs next to personal data.** Only the A/B done page and the pay page use `@csp_override`, built from `SECURE_CSP` plus the PayPal hosts (`frame-ancestors`, `object-src`, `base-uri` kept). The tracking page (address, pickup PIN) never loads the SDK. |

## Approach (and rejected alternatives)

### Layers and files
```
apps.portal | apps.storefront      (views, templates; call payments services/selectors)
        ↓
apps.payments                       (NEW: attempts, gate, refunds, webhooks, reconcile, JSON views)
        ↓                    ↘
apps.orders                   integrations.paypal   (Protocol + HTTP client + fake; the only code that talks to PayPal)
```
- `apps.payments` goes into `.importlinter` between `portal | storefront` and `orders`; a new forbidden contract keeps `integrations.paypal` out of `portal` and `storefront`. It registers its handlers in `PaymentsConfig.ready()`; `orders` never imports `payments`.
- `integrations/paypal/` follows `integrations/mail` (D0008): `protocol.py`, `client.py` (`HttpPayPalClient` on `requests`), `fake.py`, `__init__.py` `get_paypal_client()` via `settings.PAYPAL_CLIENT`.
- **JSON endpoints are plain Django views** (`JsonResponse`, Django CSRF, a strict form). DRF is not installed; three endpoints do not justify a second auth / CSRF stack. D0001 allows DRF where JS needs JSON; it does not require it.
- **Time budget** (gunicorn: 3 sync workers, 30 s): one PayPal call per request, total ≤ 15 s (connect 3 s, read 12 s), no in-request retries; webhook signature call ≤ 10 s. Retries happen only in tick tasks, each run ≤ 60 s and ≤ 20 items.

### Pay (A full, B deposit, balance)
1. The page shows PayPal buttons in the pay slot (A/B done page, or the pay page for balances) only when `payments` is configured and the order is payable for that purpose.
2. SDK `createOrder` → `POST /payments/paypal/attempts/ {order_number, purpose}`.
   - **tx 1** (lock Order, then its attempts): access (S12), purpose rules (§API), nothing in flight, amount (S5), void the previous `created` attempt, insert `PaymentAttempt(status=created, public_id, seq, invoice_id, expires_at, via_pay_token)`.
   - **HTTP** `POST /v2/checkout/orders` (`intent: CAPTURE`, one purchase unit: `amount` EUR, `custom_id = public_id`, `invoice_id`, request id `uuid5(public_id, "create")`, experience context `shipping_preference: NO_SHIPPING`, `user_action: PAY_NOW`, locale from the order language).
   - **tx 2**: store `paypal_order_id` (if the attempt was voided meanwhile → 409; no money can move without our capture except A2).
   - Return `{paypal_order_id}` only.
3. SDK `onApprove` → `POST /payments/paypal/attempts/<paypal_order_id>/capture/`.
   - **tx 1**: access; attempt `created`; not past `expires_at`; order still payable for the purpose; amount still right (else void + `409 {restart: true}`). Set `status = capturing`, `capture_started_at`, and the current capture request id. Commit — the attempt is now **in flight**.
   - **HTTP** `POST /v2/checkout/orders/{id}/capture` (one try, ≤ 15 s).
     - Capture id returned with status COMPLETED → **HTTP** `GET /v2/payments/captures/{id}` → **tx 2**: `gate.record_capture(attempt_id, capture)` = S3 → S4 (flag first) → set attempt `captured` + `paypal_capture_id` → `ledger_paypal.record_verified_capture(...)` (fires `on_ledger_changed`) → link `attempt.payment`. If the session came through a **session grant** (not a pay grant) and the token hash changed in tx 2 (first-payment mail), call `tokens.set_grant` with the new hash. Never upgrade a pay grant.
     - Capture PENDING → tx: attempt `pending` + `paypal_capture_id`; the page says "Pagamento in verifica, ti scriveremo".
     - `INSTRUMENT_DECLINED` → tx: attempt back to `created`, `capture_try += 1`; `402 {restart: true}`.
     - `ORDER_NOT_APPROVED` (capture posted without approval) → tx: back to `created`; 409.
     - Other definite declines → tx: `declined` (+ `on_ledger_changed` re-fire); message; the customer may start again.
     - Timeout / 5xx → attempt stays `capturing`; the page says "verifying"; reconcile finishes it with the **same** request id.
   - Response: `{result: "paid" | "partly_paid" | "pending" | "review", order_number, balance_due}`. The page reloads the server-rendered page; the JS never decides the outcome.

### Status table (attempts)
| Status | In flight | Exit (reconcile acts on GET order / GET capture) |
|---|---|---|
| `created` | no | `paypal_order_id` null and > 10 min old → `expired`. GET order: `APPROVED` and order still payable → capture (two-phase); `APPROVED` but not payable → `voided`; `COMPLETED` → gate (S4 decides); `CREATED` / `PAYER_ACTION_REQUIRED` past `expires_at`, `VOIDED`, or 404 → `expired`. |
| `capturing` | **yes** | GET order: `COMPLETED` → gate; still `APPROVED` → capture again (same request id; max 3 runs); not approved → back to `created`. Over 30 min with no capture → `failed` + owner alert. |
| `pending` | **yes** | GET capture: `COMPLETED` → gate; `DECLINED` / `FAILED` → `declined`. Over 24 h → flag the order (`payment_pending_long`) + alert; stays pending until PayPal settles it. |
| `captured` | no | final |
| `declined`, `voided`, `expired`, `failed` | no | **A2 final check:** every attempt with a `paypal_order_id` that ended in one of these within the last 72 h gets one GET order per reconcile run (max every 30 min); `COMPLETED` → gate (S4 flags it). |
| `needs_owner` | no (the order is flagged instead) | owner |

Refund attempts: `pending` (in flight) → `completed` / `failed` / `unknown` (§Refund); pending over 24 h → flag + alert.

### Webhook
`POST /payments/paypal/webhook/` (CSRF-exempt, outside `i18n_patterns`): S7 in the request, then a tick task `payments_webhooks` (every 1 min, `max_age` 30 min) processes `received` / `error` events whose `next_try_at` has passed. Backoff 1, 5, 15, 60, 180 min…; after 8 tries → `failed` + owner alert. Processing always re-fetches:

| Event | Action |
|---|---|
| `PAYMENT.CAPTURE.COMPLETED` | GET the capture → gate (S3, S4). Already recorded → `ok`. |
| `PAYMENT.CAPTURE.PENDING` | attempt → `pending` (if `capturing`). |
| `PAYMENT.CAPTURE.DENIED` | attempt → `declined` (+ re-fire); alert if the order was waiting on it. |
| `PAYMENT.CAPTURE.REFUNDED` | GET the refund → parent capture id parsed from `links[rel=up]` with a strict regex → must be one of our PayPal `payment` rows. Match: `RefundAttempt` by refund id, else by `custom_id` (= request id) → finish it. No match but a **pending** refund attempt on that capture without a refund id → `error` (retry later). Otherwise → dashboard refund: gate writes the refund row, no credit, `flag_review(order, "dashboard_refund")`. |
| `PAYMENT.REFUND.PENDING` / `.FAILED` | update the matching refund attempt. |
| `PAYMENT.CAPTURE.REVERSED` | GET the resource by id (shape fixed from a sandbox fixture) → parent capture ours → flag first, then `ledger_paypal.record_paypal_reversal(...)` with `paypal_refund_id` = resource id and `event_key = "reversal:<id>"`; `on_reversal` revokes Verified. |
| `CUSTOMER.DISPUTE.CREATED` / `.UPDATED` | `flag_review(order, "dispute")`, alert. No money row. |
| `CUSTOMER.DISPUTE.RESOLVED` | alert with the outcome; reinstatement per R7. |
| anything else | `ignored`. |

The webhook **never captures**.

### Reconcile and sweep (tick tasks)
- `payments_reconcile` (every 5 min, `max_age` 30 min, ≤ 60 s, ≤ 20 attempts + 20 refund attempts per run): applies the status table and the refund rules, oldest first.
- `payments_sweep` (daily, A1): for each PayPal capture row on an order that is not final, or Delivered / Partially returned in the last 180 days: GET the capture; if PayPal shows `REFUNDED`, `PARTIALLY_REFUNDED` or `REVERSED` beyond what the ledger has for that capture → flag the order (`paypal_mismatch`) + alert. The sweep never writes money; webhooks, reconcile and the owner do. It catches lost webhooks.
- `payments_purge` (daily): blank webhook bodies older than 90 days. `payments_staff_summary` (daily): per-user staff money summary to the owner.

### Refund (owner)
`payments.services.refunds.start_refund(order, capture_payment, amount, reason, actor)`:
- **tx 1** (lock Order, its `Payment` rows, its refund attempts): owner only (re-auth like plan-017 money saves); the capture is a PayPal `payment` row of this order; `amount ≤ refundable` (S16). Reason rules: `cancel` — order Cancelling · `refused` — Delivery refused · `late` — Expired, Rejected or Cancelled with money left · `correction` — any status, amount ≤ overpaid (`−balance`) minus pending refunds that will carry no credit · `return` — plan-012 service API only. Insert `RefundAttempt(pending, request_id)`.
- **HTTP** `POST /v2/payments/captures/{id}/refund` (`amount` EUR, `custom_id = request_id`, `note_to_payer`, request id) — one try.
- **HTTP** `GET /v2/payments/refunds/{refund_id}` → **tx 2**: `COMPLETED` → set attempt `completed` first → gate: credit by plan-005's owner-refund formula (S17) → `ledger_paypal.record_paypal_refund(...)` (refund row + credit; fires `on_ledger_changed`, which may finish a cancel because nothing is in flight now). `PENDING` → stays pending. `FAILED` → `failed` + re-fire + alert.
- Timeout → stays pending; reconcile repeats with the same request id **only within the idempotency window** (A8: confirmed in the sandbox; assume 1 h until then); after it → `unknown` + owner alert (the owner checks the PayPal dashboard; a matching webhook still finishes it by `custom_id`).
- A `cancel` refund that lands on an order that is no longer Cancelling → written and flagged.
- `classify_dashboard_refund(refund_payment, reason, actor)` (owner): adds the credit through `ledger_paypal` (same formula, allowed on New because it is tied to a PayPal refund row) and clears that reason with `clear_review`.

### QR pay token and pay page (F3, F9)
- New module **`apps/orders/services/pay_token.py`** (owned by plan-006; plan-005 reserved the columns): `issue_pay_token(order, *, actor) -> str` (staff or owner; Shipped or Ready; balance > 0; stores the SHA-256 hash, expires in 15 min, clears `used_at`; returns the raw token once) and `verify_pay_token(order, raw) -> bool` (constant-time, not expired, not used).
- `GET /<lang>/order/<number>/pay/` (rate-limited). With `?p=<token>` valid → session **pay grant** (`pay_grants`: order id → hash prefix + expiry ≤ token expiry) → redirect without the token. Without a token → needs `can_view`. The page shows the logo, order number, amount and buttons; no items, address, PIN or customer data.
- A capture made under a pay grant sets `pay_token_used_at`.
- Portal `GET /portal/payments/orders/<number>/collect/` (staff): issues the token, shows the QR (server-side SVG via `segno`) and the link, polls the payment state every 3 s (HTMX) until the balance is 0.

### Rejected alternatives
Client-side capture · intent AUTHORIZE for deposit + balance (authorizations expire) · capturing from `CHECKOUT.ORDER.APPROVED` · PayPal's server SDK · holding the order lock across the HTTP call (v2.1) · processing webhooks inside the request (a crash after the 200-path store loses the event: review A1) · trusting the capture-call response as gate input (its `captures[]` lacks `supplementary_data`; review A2) · DRF.

## Work packages (non-overlapping files)
Edits to plan-005 files are limited to the rows marked **(plan-005 file)**.

| WP | Owner files | Content |
|---|---|---|
| **WP1 PayPal adapter** | `integrations/paypal/{__init__,protocol,client,fake,redact}.py`, `tests/integrations/test_paypal_client.py` | Protocol: `create_order`, `get_order`, `capture_order`, `get_capture`, `refund_capture`, `get_refund`, `verify_webhook_signature(raw_body, headers)`, `get_webhook(webhook_id)`. No generic GET-by-URL. In-memory token cache, ≤ 15 s per call, no internal retries, typed errors (`Timeout`, `Declined(issue)`, `NotApproved`, `AlreadyCaptured`, `NotFound`, `ServerError`), `debug_id` kept, payer data redacted. Fake: scripted responses, call log, asserts no DB transaction is open (S15), `reset()`. |
| **WP2 Models & migrations** | `apps/payments/{apps,models,admin}.py`, `apps/payments/migrations/0001_initial.py`, `config/settings/{base,test,prod}.py`, `.importlinter`, `tests/test_architecture.py`, `pyproject.toml` + `uv.lock` (`segno`) | Tables below, read-only admin, settings, import contracts. |
| **WP3 Ledger writers + gate + attempts** | `apps/orders/services/ledger_paypal.py` **(plan-005 file: fill the stub)**, `apps/orders/services/pay_token.py` (new), `apps/orders/transitions.py` **(plan-005 file: `_abort_allowed` also refuses while a payment is in flight, A10)**, `apps/payments/services/{gate,attempts}.py`, `apps/payments/hooks.py` | Writers: `record_verified_capture`, `record_paypal_refund` (with credit), `record_paypal_refund_credit` (classify), `record_paypal_reversal`, `record_paypal_reinstatement` — caller holds the Order lock; insert; `add_event`; `fire_on_ledger_changed`; reversal also `fire_on_reversal`. Gate S3 / S4. `create_attempt`, `begin_capture`, `finish_capture`, the `void_open_attempts` and `has_payment_in_flight` handlers, the re-fire helper. Pay token. |
| **WP4 Refunds, webhooks, reconcile, tasks** | `apps/payments/services/{refunds,webhooks,reconcile,sweep,summary}.py`, `apps/payments/tasks.py` | §Refund, §Webhook processing, §Status table, sweep, purge, staff summary, signature-failure counter. Tick registrations in `PaymentsConfig.ready()`. |
| **WP5 JSON endpoints** | `apps/payments/{views,forms,urls}.py`, `config/urls.py` (one include outside `i18n_patterns`) | Create, capture, webhook. Rate limits before any transaction. |
| **WP6 Storefront UI** | `apps/payments/selectors.py` (`pay_slot(order, request)`), `apps/storefront/views/checkout.py` (done page context + `@csp_override`), `apps/storefront/views/tracking.py` (pay link only), new `apps/storefront/views/pay.py`, `apps/storefront/urls.py`, `templates/storefront/payments/{_paypal,pay_page}.html`, `templates/storefront/orders/_pay_slot.html`, `templates/storefront/checkout/done_waiting.html`, `static/storefront/js/paypal.js`, `static/storefront/css/` (pay styles), `locale/*` | Buttons for full / deposit (done page) and balance (pay page), every state; tracking shows only the link. Mobile first. |
| **WP7 Portal** | `apps/portal/payments/{views,urls}.py`, `templates/portal/payments/{review,order,collect}.html`, `apps/portal/menu.py` | Owner: *Needs review* list (clear → `clear_review`; classify dashboard refund); order money panel (ledger with badges, fee / net, refundable per capture, refund form with reason, re-auth). Staff: Collect QR screen. plan-008 links to these. |
| **WP8 Emails & go-live** | `apps/payments/emails.py` (`on_event` handler), `templates/notify/{payment_received,order_refunded}/*`, `apps/orders/hooks.py` + `apps/orders/checks.py` **(plan-005 files: a `go_live_check` registry replaces the two plan-006 placeholder lines)**, `apps/payments/checks.py`, `apps/payments/management/commands/paypal_check.py` | F10, F11, S13. Mails only queue. |
| **WP9 Tests, docs, ops** | `apps/payments/tests/*` (fixtures in `tests/fixtures/paypal/*.json`), `tests/e2e/test_paypal_ui.py` (fake client, UI states), `docs/ops/paypal.md`, docs in §Docs, `.x/.test/plan-006-sandbox.md` | T01–T56; ops runbook (sandbox setup, webhook registration, tunnel, rotation, sandbox → live). |

Order: WP1 + WP2 → WP3 → WP4 ∥ WP5 → WP6 ∥ WP7 ∥ WP8 → WP9 (each WP ships its own tests; WP9 adds the cross-cutting security suite).

## Data / migrations
All new tables live in `apps.payments`. **No column or CHECK is added to `orders`.** Upward links are FKs owned here.

```text
PaymentAttempt
  public_id UUID unique (→ custom_id) · order FK orders.Order PROTECT
  purpose full|deposit|balance · amount Decimal(10,2) > 0 · currency 'EUR' (CHECK)
  seq (per order) · invoice_id unique "<order number>-<seq>"
  paypal_order_id unique null · paypal_capture_id null
  status created|capturing|pending|captured|declined|voided|expired|failed|needs_owner
  status_reason (100) · capture_try (int, default 0) · capture_request_id UUID null
  last_paypal_status · last_checked_at · check_count · final_check_at null
  created_by user null · session_hash (64) · via_pay_token bool
  created_at · expires_at · capture_started_at null · finished_at null
  payment OneToOne orders.Payment null PROTECT
  CHECK status='captured' ⇒ payment IS NOT NULL
  Partial unique (order) WHERE status IN (created, capturing, pending)       -- one open attempt

RefundAttempt
  request_id UUID unique · order FK · capture FK orders.Payment PROTECT
  amount > 0 · reason return|cancel|refused|late|correction|dashboard
  status pending|completed|failed|unknown · paypal_refund_id unique null · error_text
  initiated_by user null (null only for dashboard) · created_at · first_call_at · finished_at
  payment OneToOne orders.Payment null · credit OneToOne orders.OrderCredit null
  CHECK status='completed' ⇒ payment IS NOT NULL

PayPalWebhookEvent
  event_id unique · event_type · resource_type · resource_id
  raw_body bytea null · headers json null            (blanked after 90 days)
  status received|ok|ignored|error|failed · tries · next_try_at · received_at · processed_at · error_text

PayPalCheck
  mode · client_id_hash · webhook_id · ok · detail · checked_at
```
- `expires_at`: `full` / `deposit` = `min(order.expires_at, now + 60 min)`; `balance` = `now + 60 min`; pay-grant attempts ≤ the grant expiry.
- Settings (`env.str`, default empty; `.env.example` needs every key — **the owner adds them, Claude is denied that file**): `PAYPAL_MODE` (`sandbox` | `live`), `PAYPAL_CLIENT_ID`, `PAYPAL_CLIENT_SECRET`, `PAYPAL_MERCHANT_ID`, `PAYPAL_WEBHOOK_ID`. Code settings: `PAYPAL_CLIENT` (test → fake). Prod: all five required when `ORDERS_CHECKOUT_OPEN` is True.
- New dependency: `segno` (pure-Python QR, SVG). `uv lock` refreshed.

## API contract
| Method & path | Auth | Request | Response |
|---|---|---|---|
| `POST /payments/paypal/attempts/` | Session + CSRF; `can_view` or (balance only) a pay grant | JSON `{"order_number","purpose"}`; any other key → 400 | `201 {"paypal_order_id"}` · `404` · `409 {"code"}` · `429` · `503` |
| `POST /payments/paypal/attempts/<paypal_order_id>/capture/` | Same; the attempt must belong to that order | body ignored | `200 {"result","order_number","balance_due"}` · `402 {"restart":true}` · `409 {"code"}` · `429` |
| `POST /payments/paypal/webhook/` | PayPal signature, CSRF-exempt | raw event | `200` · `400` · `500` (verify call failed) |
| `GET /<lang>/order/<number>/pay/[?p=]` | pay token or `can_view` | — | pay page or 404 |
| `GET /portal/payments/review/` | Owner | — | list |
| `GET, POST /portal/payments/orders/<number>/` | Owner (POST: CSRF + re-auth) | refund `capture, amount, reason` · classify `refund, reason` | panel / redirect |
| `GET /portal/payments/orders/<number>/collect/` | Staff | — | QR screen, HTMX status poll |

**Purpose rules (409 without calling PayPal otherwise):** `full` — New, option A, nothing paid · `deposit` — New, option B, nothing paid · `balance` — Confirmed, Shipped or Ready, balance > 0. Always 409 when: `needs_review`, Cancelling, any terminal status, something in flight (`payment_in_progress`), or (A/B) less than 2 min before the order expires. **No re-check of the customer's level** (plan-005 decided options at placement). Codes: `nothing_due`, `wrong_purpose`, `not_payable`, `payment_in_progress`, `expired`, `review`.

## UI (pages, states) — phone first (360 px)
- **A / B done page:** reserved-until line and total stay; below them the PayPal buttons (B: "Paghi ora € X · alla consegna € Y"). States: loading → popup → cancelled ("Pagamento annullato, puoi riprovare") / declined (SDK restart) / pending ("Pagamento in verifica, ti scriveremo") / paid (reload) / review ("Abbiamo ricevuto il pagamento, il negozio lo verifica") / error (retry + contact). Not configured → plan-005's current text.
- **Tracking page:** "Paga il saldo € X" link to the pay page while payable; "Pagamento in corso" while something is in flight. No SDK on this page.
- **Pay page:** logo, order number, amount, buttons. Nothing else.
- **Portal, owner:** Needs review list (cards on phone); order money panel; red review banner with "Clear" (reason required); dashboard-refund classify buttons.
- **Portal, staff:** Collect screen: big QR, amount, "In attesa del pagamento…" → "Pagato ✔".
- Every page passes ui-verifier at 360 / 390 / 768 / 1280 px (no horizontal scroll, taps ≥ 44 px, no console or CSP errors with the SDK loaded).

## Risks
| # | Risk | Mitigation |
|---|---|---|
| R1 | Signature verification fails because the body was re-serialised | Splice the raw bytes; sandbox test with a real event; T18. |
| R2 | Crash or timeout between PayPal capture and our write | Attempt stays `capturing` (in flight, max 30 min); reconcile repeats with the same request id; `ORDER_ALREADY_CAPTURED` → GET order. |
| R3 | Customer pays a balance while staff record cash | Capture tx 1 re-checks the amount; otherwise S4 writes it, flags *overpaid*, owner refunds with `correction`. |
| R4 | A staff member records fake cash and delivers | Daily per-user staff-money summary, activity log, owner-only reversals. |
| R5 | PayPal SDK needs CSP hosts or inline styles we did not list | **Checked 2026-12-16** on PayPal's JS SDK v5 "Best practices" page: allow `*.paypal.com *.paypalobjects.com` in `script-src`, `connect-src`, `frame-src`, `child-src`, `img-src` (+ `data:`), `style-src`; use a **nonce** (Django `CSP.NONCE`) for `script-src` and `style-src` instead of `'unsafe-inline'`, and pass it to the SDK tag as `nonce` + `data-csp-nonce`. PayPal also recommends `Cross-Origin-Opener-Policy: same-origin-allow-popups` for the popup: set it on the same two views only (`SecurityMiddleware` uses `setdefault`). `*.venmo.com` is left out (US only). Override only on two views; ui-verifier checks console CSP errors. |
| R6 | Resource shapes differ (reversal resource, refund `custom_id`, idempotency window) | Checked with PayPal docs at build time; fixtures copied from real sandbox events; A7 / A8 assumptions marked in code until confirmed. |
| R7 | **Reinstatement** has no documented "reinstated" capture event | Until the sandbox shows the shape, a seller-favour `CUSTOMER.DISPUTE.RESOLVED` only alerts and flags; no automatic reinstatement row. The balance can only look higher (delivery blocked), never lower. `record_paypal_reinstatement` exists and is wired once the shape is confirmed. |
| R8 | PayPal outage | 503 with a friendly message; the order stays reserved until expiry; reconcile catches up. |
| R9 | Webhooks cannot reach a dev PC | Reconcile + sweep cover every money path without webhooks; webhook tests in dev use a tunnel (`docs/ops/paypal.md`). |
| R10 | No sandbox keys yet | WP1–WP9 build and test with the fake client; only the manual run needs keys. |
| R11 | Slow PayPal ties up the 3 gunicorn workers | One call per request, ≤ 15 s; all retries in ticks with a 60 s budget. |
| R12 | A customer captures from the browser with only the client id | Our JS never does it; reconcile's final check (72 h) finds it; S4 flags it when the attempt was no longer valid. |

## Verification
**Automated:** `ruff check . && ruff format --check . && mypy && lint-imports && pytest apps/payments apps/orders integrations tests -q`. Concurrency tests on PostgreSQL (`TransactionTestCase` + threads). "No transaction open during a PayPal call" is checked in `TransactionTestCase` or with the `_from_testcase` approach of `apps/stock/services/locks.py:24-41` (plain `TestCase` always reports an atomic block).

| Test | Proves |
|---|---|
| T01 amount / status / capture id in any request → 400 or ignored · T02 another customer's order, no grant, expired grant, pay grant used for `full` → 404 (except a counter sale held in New, plan-024) | S1, S5, S12 |
| T03 other merchant → no row, alert · T04 our merchant non-EUR → no row, order flagged, expiry skips it · T05 no attempt match (orphan) → no row, alert · T06 `custom_id` mismatch with a matching PayPal order id → row + flag · T07 amount with 3 decimals → refused | S3, S4 |
| T08 amount ≠ attempt, and A captured above total → flagged **before** the insert, never auto-confirmed | S4 |
| T09 capture twice → one row · T10 capture endpoint + webhook + reconcile in parallel threads → one row | S6 |
| T11 timeout then reconcile → same request id, one row · T12 `ORDER_ALREADY_CAPTURED` → recorded · T13 `INSTRUMENT_DECLINED` → next capture uses a new request id | S6, F4 |
| T14 bad signature → 400, nothing stored · T15 duplicate event: no-op only when `ok`/`ignored`; an `error` event is retried · T16 stale time / missing headers / body > 256 KB → 400, **no outbound call** · T17 verify call fails → 500, nothing stored | S7 |
| T18 verify request contains the raw bytes unchanged (byte compare) · T19 webhook with an altered amount → the re-fetched amount is used | S7, R1 |
| T20 webhook processing fails (GET timeout) → retried with backoff; after 8 tries → `failed` + alert | S7, A1 |
| T21 capture PENDING → not confirmed; COMPLETED later → recorded, A confirmed by plan-005 · T22 B deposit captured → `deposit_received`, still New | S10 |
| T23 only `gate` imports `ledger_paypal`; `storefront` / `portal` imports of `ledger_paypal` or `integrations.paypal` fail lint-imports | S2 |
| T24 payments admin read-only | S9 |
| T25 staff refund → 403 · above refundable (refunds + reversals + pending subtracted) → refused · T26 two refund POSTs at once → one PayPal call | S16 |
| T27 portal refund whose webhook arrives first (no refund id yet) → matched by `custom_id`, recorded once, with its credit | S16, A7 |
| T28 refund timeout inside the window → repeated with the same id; outside → `unknown` + alert, no second call | S16, A8 |
| T29 dashboard refund → refund row, no credit, flagged; owner classify → credit added (also on New) | S17, S18 |
| T30 last cancel refund completes → cancel finishes in the same transaction (re-fire) | S15, A3 |
| T31 `abort_cancel` while a cancel refund is pending → refused; a cancel refund landing on a non-Cancelling order → flagged | A10 |
| T32 Delivery refused deposit refund (`refused`) → refund + credit, balance stays 0 | F6, A9 |
| T33 reversal → row with refund id, balance > 0, flagged before the insert, `deliver()` refused, Verified revoked; the same resource twice → one row | S11, S6, F7 |
| T34 refunds + reversals above the capture → written and flagged | S16 |
| T35 done / tracking / pay GET with any params → no change; tracking never includes the SDK | S1, S21 |
| T36 capture on a voided / expired attempt → 409, PayPal not called · T37 capture found later for a voided attempt (browser-side capture) → row + flag via the final check | S4, S14, A2 |
| T38 `expire_due`, `start_cancel`, `abort_cancel`, `refuse_delivery`, `switch_to_c`, staff payment refused while `capturing` / `pending` / refund pending; allowed with only a `created` attempt, which is voided | S15 |
| T39 status table: every non-final state reaches an exit (stale created, capturing > 30 min, not-approved capture, pending > 24 h flagged) | S15, A5 |
| T40 no DB transaction is open during any PayPal client call | S15 |
| T41 purpose rules → 409 without a PayPal call | API |
| T42 staff clear / classify → 403; owner clear → flag cleared, no ledger row | S18 |
| T43 system checks (bad mode, partial keys, fake client outside tests) · `paypal_check` writes `PayPalCheck`; `go_live_gaps()` ignores it after a key changes | S13, F11 |
| T44 redaction: no payer email / name / address in logs or stored data · purge blanks bodies after 90 days | S20 |
| T45 CSP: done and pay pages carry the PayPal hosts and still `frame-ancestors 'none'`, `object-src 'none'`; other pages keep the global CSP | S21 |
| T46 pay token: 15 min, single use, constant-time, wrong order → 404; pay page shows no personal data; pay grant never becomes a view grant after capture | F9, S12, A11 |
| T47 session grant renewed after a first-payment rotation; not renewed for a pay grant | A11 |
| T48 balance mail queued for balance payments only; refund mail queued; no HTTP in `on_event` | F10 |
| T49 reconcile: browser closed after approval → captured; stale created → expired; capturing after timeout → finished; pending refund → finished | F5 |
| T50 sweep: PayPal shows a refund / reversal the ledger lacks → flagged + alert, no money row | A1 |
| T51 one PayPal call per request; client timeouts ≤ 15 s; tick runs stop at 60 s / 20 items | A6, R11 |
| T52 signature-failure spike → one alert · staff-money summary content | S19 |
| T53 rate limits on create, capture, pay page | S12 |
| T54 OAuth token not stored in the DB cache | S13 |
| T55 webhook processing of every event type in §Webhook with sandbox-shaped fixtures | S7 |
| T56 happy paths with the fake client: A · B + balance · QR balance · partial and full refunds | F1–F9 |

CI grep (cheap, not proof): no JS `actions.order.capture(`, no "simulate" / "fake" payment code outside `integrations/paypal/fake.py` and tests.

**Manual sandbox run** (`.x/.test/plan-006-sandbox.md`; needs the owner's sandbox keys in `.env` and a tunnel): A full · B deposit + balance after staff confirm · close the browser after approval → captured by reconcile · card decline → restart · partial refund in the portal + the rest in the PayPal dashboard · resend an old webhook → no duplicate · change the amount in devtools → no effect · QR balance at delivery · a sandbox dispute and reversal (record the shapes as fixtures) · confirm the refund `custom_id` and the idempotency window (A7, A8).

**Review gate:** `reviewer` + `security-auditor` on every WP; this plan had its independent adversarial review on 2026-12-15 (amendments below).

## Docs to fix during the build
- `docs/architecture/data-model.md` §7: drop `Payment.attempt` and `OrderCredit.refund_attempt` (reverse FKs in `payments`), `related_capture` → `related_payment`.
- `docs/decisions/0004-payments-ledger.md`: owner reversals are for non-PayPal rows; PayPal corrections are refunds; system reversals come from PayPal.
- `docs/decisions/0006-paypal-verification-gate.md`: gate input is a GET by id; webhooks processed asynchronously; reconcile final check.
- `docs/BRD/02-orders-payments.md` §4 formula with reinstatement; §7 owner alerts on Telegram with email fallback.
- `docs/architecture/process-flows.md`: deposit "30 % / € 10" is the default, configurable (plan-017).

## Owner questions (defaults used if there is no answer)
| # | Question | Default |
|---|---|---|
| Q1 | May a customer pay a **New C order** before staff confirm it? | **No** (as built): Pay balance opens after confirmation, so a rejected order never needs a refund. |
| Q2 | Money that arrives late for an Expired / Cancelled / Rejected order: automatic refund, or the owner refunds from *Needs review*? | **The owner refunds** (reason `late`, amount pre-filled). Money never goes out without a person. |
| Q3 | Buttons: PayPal + card + "Paga in 3 rate"? | **All three** (BRD 02 §1). |

## What the owner must provide (not needed to start building)
- **Sandbox (manual run):** PayPal Developer account → sandbox app (client id + secret), the sandbox business account's merchant id, a sandbox webhook id. In `.env` only.
- **`.env.example`:** the five `PAYPAL_*` keys with empty values (Claude is denied that file).
- **Live (plan-015):** the shop's PayPal Business account (Italy), live keys, live webhook on `nrgiftshop.it`.

## Review amendments v2.3 (2026-12-15)
Independent adversarial review of v2.2 (architect). Verdict: "reject as written; approve once 1–11 are amended". All findings are folded into the text above.

| # | Sev. | Finding | Resolution |
|---|---|---|---|
| A1 | Blocker | Webhook processed in the request; a crash after storing the event makes the PayPal retry a no-op → reversals / dashboard refunds lost, goods shipped for reversed money | S7 + §Webhook: store fast, process in a tick with retries; dedupe only on `ok`/`ignored`; daily `payments_sweep` compares PayPal capture status with the ledger |
| A2 | Blocker | Captured money dropped: S3 failure → `failed` → order expires with money in our account; capture-call response lacks `supplementary_data`; `custom_id` lookup; browser-side capture invisible | S2 (gate input = GET capture), S3 split (other merchant / non-EUR / orphan / write + flag), lookup by `paypal_order_id`, reconcile final check (72 h) |
| A3 | Major | Last cancel refund fires the hook while its attempt is still pending → cancel never finishes | S15: status saved before the writer + re-fire on every exit from in flight |
| A4 | Major | S4 flag after the writer → `try_auto_confirm` already ran | S4: flag first, then insert |
| A5 | Major | In-flight states with no exit (DoS by a customer) | §Status table; `approved` state dropped |
| A6 | Major | Same capture request id after a decline; in-request retries exceed gunicorn's 30 s | `capture_try` + per-try id; one call per request ≤ 15 s; tick budgets |
| A7 | Major | Portal refund races its own webhook → recorded as dashboard, credit lost | refund `custom_id = request_id`; pending attempt without id → retry event later |
| A8 | Major | Repeat refund after the idempotency window → double refund | repeat only inside the window; then `unknown` + owner |
| A9 | Major | No refund path for Delivery refused deposits | reason `refused` (and `late`) |
| A10 | Major | `abort_cancel` ignores a pending refund | plan-005 `_abort_allowed` also checks in flight; cancel refund on non-Cancelling → flag |
| A11 | Major | `set_grant` after capture turns a QR pay grant into a 24 h view grant (address, PIN) | renew only a session grant, only after a payment-event rotation |
| A12 | Minor | Reversal and refund rows can double-count | reversal rows carry `paypal_refund_id`; cap refunds + reversals per capture |
| A13 | Minor | Credit computed in tx 1 | computed in tx 2 with plan-005's formula; `correction` limit subtracts pending no-credit refunds |
| A14 | Minor | S2 said only `gate` calls the writers, the text said otherwise | all writers go through gate functions |
| A15 | Minor | `get_resource(url)` = SSRF / token leak surface | dropped; parse the capture id from `links[rel=up]` with a strict regex |
| A16 | Minor | "no open transaction" test cannot pass under `TestCase` | `TransactionTestCase` or the stock `_from_testcase` approach |
| A17 | Minor | No record of a passing `paypal_check` | `PayPalCheck` table compared with current settings |
| A18 | Minor | "attempt expired" by wall clock flags normal reconcile captures | defined by attempt status at capture start / find |
| A19 | Minor | CSP override replaces the whole policy; SDK next to address / PIN; 64 KB body; `/pay/` unthrottled; "exactly 2 places" | override built from `SECURE_CSP`; buttons only on done and pay pages; 256 KB; rate limit; "at most 2 decimals" |
| A20 | Minor | Missing `paypal_capture_id` on attempts, dashboard-refund classify action, phantom void endpoint, OAuth token in DB cache | added / removed / in-memory cache |

## Change log
- **v2.3 (2026-12-15):** adversarial review amendments A1–A20 (table above). Tests T01–T56.
- **v2.2 (2026-12-15):** rewritten on plan-005 as built: `ledger_paypal` writers, two-phase calls with no HTTP under a lock, `integrations/paypal/` behind a Protocol, plain Django JSON views, plan-005 purpose rules and hook names, QR pay-token service, go-live check registry, alerts through `notify`, per-view CSP, conservative reinstatement.
- v2.1 (2026-12-09): aligned with plan-005 v2 (verified-PayPal confirm rule, review on terminal states, frozen total, pay-only QR token, hook registry, shared `shop_tick`).
- v2 (2026-12-09): first adversarial review: authenticity vs business fit, partial unique capture id, refund attempts, credits, expiry guard, QR collection, webhook hardening, PII purge, rotation runbook, dead-man alert, tests T01–T36.
