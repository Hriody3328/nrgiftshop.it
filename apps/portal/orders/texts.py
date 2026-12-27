"""Words for the order screens: labels of statuses, methods, timeline events and actions, and the
translation of service refusals. Plain data; no queries."""

from django.utils.translation import gettext_lazy, gettext_noop

from apps.orders import actions
from apps.portal.payments.selectors import choice_label

# The reason the services get when staff approve a customer's cancel request. A fixed msgid: the
# customer's own request text is never copied into the timeline (plan-007 rule, plan-008 2.4).
APPROVE_REASON = gettext_noop("Cancelled at the customer's request")

# Shown on a counter sale's detail page (plan-022 AC11): a sale is undone by a return, not an edit.
COUNTER_UNDO_NOTE = gettext_lazy("To undo this sale, start a return.")

# A held PayPal counter sale (status New, plan-024): what the lists and the order page call it.
WAITING_PAYPAL = gettext_lazy("Waiting for PayPal")

STATUS_CLASS = {
    "new": "warn",
    "confirmed": "",
    "shipped": "",
    "ready_for_pickup": "",
    "delivered": "",
    "rejected": "bad",
    "expired": "off",
    "cancelling": "warn",
    "cancelled": "off",
    "delivery_refused": "bad",
    "partially_returned": "warn",
    "returned": "off",
}

DELIVERY_LABELS = {
    "standard": gettext_lazy("Standard delivery"),
    "express": gettext_lazy("Express delivery"),
    "pickup": gettext_lazy("Store pickup"),
}
OPTION_LABELS = {
    "A": gettext_lazy("Pay now"),
    "B": gettext_lazy("Deposit"),
    "C": gettext_lazy("Pay later"),
}
KIND_LABELS = {
    "payment": gettext_lazy("Payment"),
    "refund": gettext_lazy("Refund"),
    "reversal": gettext_lazy("Reversal"),
    "reinstatement": gettext_lazy("Reinstatement"),
}
# Timeline events written by `apps.orders` and `apps.fulfilment` (unknown ones fall back to a
# readable form of the type).
EVENT_LABELS = {
    "sorry_sent": gettext_lazy("Sorry coupon sent"),  # marketing.coupon.sorry_sent (plan-011 D8)
    "placed": gettext_lazy("Order placed"),
    "auto_confirmed": gettext_lazy("Confirmed automatically"),
    "confirmed": gettext_lazy("Confirmed"),
    "shipped": gettext_lazy("Shipped"),
    "ready_for_pickup": gettext_lazy("Ready for pickup"),
    "delivered": gettext_lazy("Delivered"),
    "rejected": gettext_lazy("Rejected"),
    "expired": gettext_lazy("Expired"),
    "cancelling": gettext_lazy("Cancelling"),
    "cancelled": gettext_lazy("Cancelled"),
    "cancel_aborted": gettext_lazy("Cancel aborted"),
    "delivery_refused": gettext_lazy("Delivery refused"),
    "deposit_received": gettext_lazy("Deposit received"),
    "cancel_requested": gettext_lazy("Customer asked to cancel"),
    "cancel_request_approved": gettext_lazy("Cancel request approved"),
    "cancel_request_declined": gettext_lazy("Cancel request declined"),
    "payment_recorded": gettext_lazy("Payment recorded"),
    "payment_reversed": gettext_lazy("Payment reversed"),
    "credit_recorded": gettext_lazy("Credit recorded"),
    "manual_refund": gettext_lazy("Refund recorded"),
    "pin_failed": gettext_lazy("Wrong pickup PIN"),
    "pin_reset": gettext_lazy("Pickup PIN reset"),
    "review_flagged": gettext_lazy("Flagged for review"),
    "review_cleared": gettext_lazy("Review cleared"),
    "tracking_replaced": gettext_lazy("Tracking number replaced"),
    "option_switched": gettext_lazy("Switched to pay-later"),
    "account_linked": gettext_lazy("Linked to an account"),
    "counter_sale": gettext_lazy("Counter sale"),
    "counter_paypal_started": gettext_lazy("PayPal QR sale started"),
    "counter_paypal_switched": gettext_lazy("Paid another way instead of PayPal"),
    "counter_paypal_done": gettext_lazy("PayPal QR sale completed"),
    "details_edited": gettext_lazy("Details edited"),
    "pay_token_issued": gettext_lazy("Payment QR shown"),
    "pay_token_used": gettext_lazy("Payment link used"),
    "retracked": gettext_lazy("Tracking number replaced"),
    "paypal_payment": gettext_lazy("PayPal payment"),
    "paypal_reversal": gettext_lazy("PayPal payment reversed"),
    "paypal_reinstatement": gettext_lazy("PayPal payment reinstated"),
    "paypal_refund_classified": gettext_lazy("PayPal refund classified"),
    "return_created": gettext_lazy("Return recorded"),
    "return_requested": gettext_lazy("Return requested"),
    "return_approved": gettext_lazy("Return approved"),
    "return_rejected": gettext_lazy("Return rejected"),
    "return_received": gettext_lazy("Return received and checked"),
    "return_refund_started": gettext_lazy("Return refund started"),
    "return_refunded": gettext_lazy("Return refunded"),
    "return_closed": gettext_lazy("Return closed without refund"),
    "return_refund_late": gettext_lazy("Return refund arrived late"),
    "return_part_dropped": gettext_lazy("Return refund part dropped"),
    "return_refund_amount_differs": gettext_lazy("Return refund has another amount"),
    "partially_returned": gettext_lazy("Partially returned"),
    "returned": gettext_lazy("Returned"),
    "tax_free_added": gettext_lazy("Tax Free record added"),
    "tax_free_state": gettext_lazy("Tax Free state changed"),
    "tax_free_review": gettext_lazy("Tax Free record needs a look"),
}

# plan-023: the Tax Free record of a counter sale
TAX_FREE_STATE_LABELS = {
    "issued": gettext_lazy("Issued"),
    "validated": gettext_lazy("Validated"),
    "cancelled": gettext_lazy("Cancelled"),
}
TAX_FREE_STATE_CLASS = {"issued": "warn", "validated": "", "cancelled": "off"}
TAX_FREE_REASON_LABELS = {
    "": gettext_lazy("No reason"),
    "reissued": gettext_lazy("Re-issued"),
    "customs_refused": gettext_lazy("Customs refused"),
    "other": gettext_lazy("Other"),
}

# Staff payment methods (never PayPal: S06). Labels come from the money screens.
COLLECT_METHODS = ("cash", "card_terminal", "bank_transfer")
REFUSE_DEPOSIT = ("keep", "refund")

# Buttons and headings per action key.
ACTION_LABELS = {
    actions.CONFIRM: gettext_lazy("Confirm"),
    actions.REJECT: gettext_lazy("Reject"),
    actions.SHIP: gettext_lazy("Ship"),
    actions.READY: gettext_lazy("Ready for pickup"),
    actions.DELIVER: gettext_lazy("Deliver"),
    actions.COLLECT: gettext_lazy("Collect & deliver"),
    actions.PAY: gettext_lazy("Record payment"),
    actions.REFUSE: gettext_lazy("Delivery refused"),
    actions.CANCEL: gettext_lazy("Cancel order"),
    actions.APPROVE_CANCEL: gettext_lazy("Approve cancel request"),
    actions.DECLINE_CANCEL: gettext_lazy("Decline cancel request"),
    actions.RETRACK: gettext_lazy("Change tracking number"),
    actions.SWITCH_TO_C: gettext_lazy("Switch to pay-later"),
    actions.RESET_PIN: gettext_lazy("Reset pickup PIN"),
    actions.ABORT_CANCEL: gettext_lazy("Abort cancel"),
    actions.REMOVE_VERIFIED: gettext_lazy("Remove Verified"),
}


def action_label(key: str) -> str:
    return str(ACTION_LABELS.get(key, key))


def status_label(status: str) -> str:
    return choice_label("order_status", status)


def method_label(method: str) -> str:
    return choice_label("method", method)


def delivery_label(method: str) -> str:
    label = DELIVERY_LABELS.get(method)
    return str(label) if label else ""


def option_label(option: str) -> str:
    label = OPTION_LABELS.get(option)
    return str(label) if label else ""


def kind_label(kind: str) -> str:
    return str(KIND_LABELS.get(kind, kind))


def tax_free_label(state: str) -> str:
    label = TAX_FREE_STATE_LABELS.get(state)
    return str(label) if label else ""


def event_label(event_type: str) -> str:
    label = EVENT_LABELS.get(event_type)
    return str(label) if label else event_type.replace("_", " ").capitalize()


def activity_label(action: str) -> str:
    """An ActivityLog action (`order.pin_reset`, `shipment.retracked`) in words."""
    return event_label(action.rsplit(".", 1)[-1])
