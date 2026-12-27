# 0006 — PayPal: one verification gate, server-side capture, no client trust

_Status: **accepted** · 2026-12-09 · updated 2026-12-16 (plan-006 build) · plan: [plan-006](../plan-006/plan.md)_

## Context
Payment bypass is the highest business risk: an order marked paid or confirmed without real money. The browser, forged webhooks, replayed calls, staff entries and race conditions are all possible ways in.

## Decision
- Orders v2 with intent `CAPTURE`. Create **and capture on our server**. The browser only relays the PayPal order id.
- **One PayPal order per payment attempt** (full / deposit / balance). The amount is fixed by the server from the frozen order.
- **One function writes PayPal money into the ledger:** `record_verified_capture()`. Its input is always a **GET by id** that our server made itself (`get_capture`, `get_refund`): never a browser value, a webhook payload or the body of the capture call. It checks status, exact amount, EUR, our merchant id, the attempt (found by the PayPal order id, `custom_id` only cross-checks) and the order state. Any misfit flags the order **before** the row is written, so it can never auto-confirm.
- Webhooks: verify the signature with the raw body, store the event (dedupe by event id), answer 200, and **process it later in a tick task**, always by re-fetching the resource. The payload is never trusted. A daily sweep compares PayPal's capture status with the ledger to catch lost webhooks.
- **Reconcile** (every 5 min) finds captures the browser never reported, including a final check of closed attempts for 72 h, so captured money is never lost: it is recorded or flagged.
- **Money risks always alert the owner** (`apps/payments/services/alerts.py`): foreign merchant, foreign currency, orphan capture, misfit, reversal, dispute, failed or unknown refund. The first review reason of an order is kept, but a second risk still writes a timeline event and an alert.
- DB constraints make fake PayPal rows impossible: unique capture and refund ids, the `method='paypal'` ⇔ PayPal id ⇔ no staff author rule, and an append-only ledger.
- Order status only changes through domain services that read the ledger balance.
- No simulate or fake-payment code path exists in the codebase. Tests mock PayPal at the HTTP layer.

## Consequences
- A little more code (attempt model, reconcile job) in exchange for one small, auditable place where money enters the system.
- Every rule has an automated test (plan-006 T01–T36). CI must stay green before deploy.

## Note 2026-12-26 (plan-024, PayPal QR at the counter)
The gate is unchanged. A counter sale is held as a store order in New (option A) and is delivered by an `on_ledger_changed` handler that runs after the gate has written the verified payment, inside a savepoint: a delivery error flags the order (`store_completion_failed`) and never removes the payment row. A pay grant from the QR may pay `full` for such a held sale only; every other order still allows `balance` only.
