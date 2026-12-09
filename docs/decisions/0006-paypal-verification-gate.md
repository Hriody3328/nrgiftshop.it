# 0006 — PayPal: one verification gate, server-side capture, no client trust

_Status: **accepted** · 2026-12-09 · plan: [plan-006](../plan-006/plan.md)_

## Context
Payment bypass is the highest business risk: an order marked paid or confirmed without real money. The browser, forged webhooks, replayed calls, staff entries and race conditions are all possible ways in.

## Decision
- Orders v2 with intent `CAPTURE`. Create **and capture on our server**. The browser only relays the PayPal order id.
- **One PayPal order per payment attempt** (full / deposit / balance). The amount is fixed by the server from the frozen order.
- **One function writes PayPal money into the ledger:** `record_verified_capture()`. It only accepts data re-fetched from the PayPal API, and checks status, exact amount, EUR, our merchant id, `custom_id` and the attempt state.
- Webhooks: verify the signature with the raw body, dedupe by event id, then re-fetch. The payload is never trusted.
- DB constraints make fake PayPal rows impossible: unique capture and refund ids, the `method='paypal'` ⇔ PayPal id ⇔ no staff author rule, and an append-only ledger.
- Order status only changes through domain services that read the ledger balance.
- No simulate or fake-payment code path exists in the codebase. Tests mock PayPal at the HTTP layer.

## Consequences
- A little more code (attempt model, reconcile job) in exchange for one small, auditable place where money enters the system.
- Every rule has an automated test (plan-006 T01–T36). CI must stay green before deploy.
