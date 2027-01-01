"""Words for the return screens. Plain data; no queries."""

from django.utils.translation import gettext_lazy

from apps.orders.models import ReturnStatus

STATUS_LABELS = {
    "requested": gettext_lazy("Requested"),
    "approved": gettext_lazy("Approved"),
    "rejected": gettext_lazy("Rejected"),
    "received": gettext_lazy("Received"),
    "refunding": gettext_lazy("Refunding"),
    "refunded": gettext_lazy("Refunded"),
    "closed": gettext_lazy("Closed"),
}
STATUS_CLASS: dict[str, str] = {
    ReturnStatus.REQUESTED: "warn",
    ReturnStatus.APPROVED: "",
    ReturnStatus.REJECTED: "bad",
    ReturnStatus.RECEIVED: "warn",
    ReturnStatus.REFUNDING: "warn",
    ReturnStatus.REFUNDED: "",
    ReturnStatus.CLOSED: "off",
}
REASON_LABELS = {
    "changed_mind": gettext_lazy("Changed mind"),
    "damaged": gettext_lazy("Damaged"),
    "wrong_item": gettext_lazy("Wrong item"),
    "other": gettext_lazy("Other"),
}
REASON_ICONS = {"changed_mind": "undo", "damaged": "alert", "wrong_item": "swap", "other": "dots"}
# All / Online / Counter above the list, as on the orders list: (order channel, label, icon)
CHANNELS = (
    ("", gettext_lazy("All"), "layers"),
    ("online", gettext_lazy("Online"), "globe"),
    ("store", gettext_lazy("Counter"), "store"),
)
# the cards above the list (stock.css `s-stat`): (status key, label, icon); each shows its count
CHIPS = (
    ("open", gettext_lazy("Open"), "undo"),
    ("approve", gettext_lazy("To approve"), "clipboard"),
    ("receive", gettext_lazy("To receive"), "truck"),
    ("refund", gettext_lazy("To refund"), "cash"),
    ("done", gettext_lazy("Done"), "check"),
    ("all", gettext_lazy("All"), "layers"),
)
PART_STATUS_LABELS = {
    "pending": gettext_lazy("Pending"),
    "completed": gettext_lazy("Done"),
    "failed": gettext_lazy("Failed"),
    "dropped": gettext_lazy("Dropped"),
}
PART_STATUS_CLASS = {"pending": "warn", "completed": "", "failed": "bad", "dropped": "off"}


def status_label(status: str) -> str:
    return str(STATUS_LABELS.get(status, status))


def reason_label(reason: str) -> str:
    return str(REASON_LABELS.get(reason, reason))
