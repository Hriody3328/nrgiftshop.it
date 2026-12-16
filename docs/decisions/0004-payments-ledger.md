# 0004 — Payments as an append-only ledger per order

_Status: **accepted** · 2026-12-09 · updated 2026-12-16 (plan-006 build)_

## Context
An order can be paid in full by PayPal, by a PayPal deposit plus cash on delivery, or later in any mix. The order must have a 0 balance before it is delivered.

## Decision
- `Payment(order, kind=payment|refund|reversal|reinstatement, method=paypal|cash|card_terminal|bank_transfer, amount, related_payment, paypal_capture_id, paypal_refund_id, paypal_event_key, recorded_by, initiated_by, created_at, note)` (`related_capture` is built as `related_payment`).
- `OrderCredit(order, amount, reason)`: lowers what the customer owes. It is used together with a refund for returns and cancellations, so a refund does not re-open a balance.
- `amount_due = total − Σ credits` · `paid = Σ payment − Σ refund − Σ reversal + Σ reinstatement` · `balance = amount_due − paid`. The payment status is calculated, never stored by hand. A negative balance = overpaid → owner review.
- PayPal rows can only come from the verification gate in [0006](0006-paypal-verification-gate.md). Staff can never create a PayPal row (DB constraint).
- Rows are never updated or deleted. A wrong entry on a **non-PayPal** row (cash, card terminal, bank transfer) gets a reversal row (owner only).
- **PayPal rows are never reversed by a person.** A PayPal correction is a refund through PayPal. A PayPal `reversal` row is written only by the system, from a PayPal chargeback or reversal that the gate verified (it carries the PayPal resource id).
- `deliver(order)` is a service function. It refuses if `balance > 0`, unless the same call records the collecting payment first (the "Collect & deliver" button).
- The PayPal capture handler and the webhook both write through one function, keyed on `paypal_capture_id`, so a repeat call has no effect.

## Consequences
- A full money trail per order. The dues and cash-collection reports are simple queries.
- No "paid" flag can drift out of sync with the real payments.
