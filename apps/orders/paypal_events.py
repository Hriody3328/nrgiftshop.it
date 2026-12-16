"""`OrderEvent.type` names written by the PayPal ledger (plan-006). One place, so the writers
(`services.ledger_paypal`) and the readers (the portal money panel) cannot drift apart."""

PAYPAL_PAYMENT = "paypal_payment"
PAYPAL_REFUND = "paypal_refund"
PAYPAL_REFUND_CLASSIFIED = "paypal_refund_classified"
PAYPAL_REVERSAL = "paypal_reversal"
PAYPAL_REINSTATEMENT = "paypal_reinstatement"
# extra review reasons recorded while the order was already flagged (the flag keeps the first)
PAYPAL_REVIEW_REASON = "paypal_review_reason"
