"""PayPal ledger writes: plan-006 fills this module (D0006 gate). NOT implemented in plan-005.

Only `apps.payments` may import it (import-linter `forbidden` contract on `apps.portal` and
`apps.storefront`). The signatures plan-006 will provide, each under the Order row lock, each
ending with `hooks.fire_on_ledger_changed(order)`:

    record_verified_capture(order, *, capture_id, amount, fee, net, verified_at) -> Payment
    record_paypal_refund(order, *, refund_id, amount, credit_amount, related_payment) -> Payment
    record_paypal_reversal(order, *, event_key, amount, related_payment) -> Payment
    record_paypal_reinstatement(order, *, event_key, amount, related_payment) -> Payment

plan-006 never confirms an order itself: `on_ledger_changed` runs `transitions.try_auto_confirm`.
"""
