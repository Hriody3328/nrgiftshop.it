"""Shape the return selectors' data for the templates. No queries, no rules."""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.http import QueryDict
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.orders.models import ReturnStatus
from apps.orders.return_selectors import (
    RefundSuggestion,
    ReturnLineView,
    ReturnPage,
    ReturnPartView,
)
from apps.payments import selectors as payment_selectors
from apps.portal.catalogue.forms.products import MoneyField
from apps.portal.orders import texts as order_texts
from apps.portal.stock.present import thumb_url

from . import texts

S = ReturnStatus


def url(name: str, number: str, **kwargs: Any) -> str:
    return reverse(f"portal:{name}", kwargs={"number": number, **kwargs})


def pill(status: str) -> dict[str, str]:
    return {"label": texts.status_label(status), "kind": texts.STATUS_CLASS.get(status, "")}


def list_row(row: dict[str, Any], *, owner: bool) -> dict[str, Any]:
    money = None
    if owner and row["status"] in (S.REFUNDING, S.REFUNDED):
        money = row["refund_total"]
    paid_back = None
    if owner and row["status"] in (S.REFUNDED, S.CLOSED):
        paid = row["paid_back"]
        # closed: only a refund that completed late; refunded: PayPal or a drop changed the sum
        if paid is not None and (row["status"] == S.CLOSED or paid != row["planned"]):
            money, paid_back = None, paid
    return {
        "id": row["id"],
        "number": row["number"],
        "url": url("return_detail", row["number"]),
        "status": pill(row["status"]),
        "status_key": row["status"],
        "counter": row["channel"] == "store",
        "customer": row["customer"],
        "reason": texts.reason_label(row["reason"]),
        "reason_icon": texts.REASON_ICONS.get(row["reason"], "dots"),
        "created_at": row["created_at"],
        "order_number": row["order_number"],
        "pcs": row["pcs"],
        "refund": money,
        "paid_back": paid_back,
    }


def progress(status: str, *, was_approved: bool, was_received: bool) -> list[dict[str, str]]:
    """Requested -> Approved -> Received -> Refunded as steps with `state` done / now / todo /
    bad. A rejected or closed return ends on that word."""
    requested, approved = texts.status_label(S.REQUESTED), texts.status_label(S.APPROVED)
    received = texts.status_label(S.RECEIVED)
    if status == S.REJECTED:
        labels = [requested, *([approved] if was_approved else []), texts.status_label(status)]
        return _steps(labels, len(labels) - 1, last="bad")
    if status == S.CLOSED:
        labels = [requested, approved, *([received] if was_received else [])]
        return _steps([*labels, texts.status_label(status)], len(labels) + 1, last="done")
    end = texts.status_label(status if status == S.REFUNDING else S.REFUNDED)
    reached: dict[str, int] = {
        S.REQUESTED: 1,
        S.APPROVED: 2,
        S.RECEIVED: 3,
        S.REFUNDING: 3,
        S.REFUNDED: 4,
    }
    return _steps([requested, approved, received, end], reached.get(status, 0), last="")


def _steps(labels: list[str], done: int, *, last: str) -> list[dict[str, str]]:
    out = []
    for i, label in enumerate(labels):
        state = "done" if i < done else ("now" if i == done else "todo")
        if last == "bad" and i == len(labels) - 1:
            state = "bad"
        out.append({"label": label, "state": state})
    return out


def line(row: ReturnLineView) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "label": row.label,
        "sku": row.sku,
        "unit_price": row.unit_price,
        "qty": row.qty,
        "restock": row.qty_restock,
        "damaged": row.qty_damaged,
        "received": row.qty_restock is not None,
        "value": row.value,
        "thumb_url": thumb_url(row.thumb),
    }


def next_step(status: str, *, owner: bool) -> dict[str, str] | None:
    """The one line that says what happens now; None when the return is finished."""
    if status == S.APPROVED:
        return {
            "icon": "clipboard",
            "title": _("Check the goods"),
            "text": _("Count what goes back to stock and what is damaged."),
        }
    if status == S.REFUNDING:
        return {
            "icon": "clock",
            "title": _("Refund on its way"),
            "text": _("A PayPal refund is still open."),
        }
    if status not in (S.REQUESTED, S.RECEIVED):
        return None
    if not owner:
        text = (
            _("The owner approves the return first.")
            if status == S.REQUESTED
            else _("The goods are checked. The owner gives the money back.")
        )
        return {"icon": "clock", "title": _("Waiting for the owner."), "text": text}
    if status == S.REQUESTED:
        return {
            "icon": "check-square",
            "title": _("Approve this return?"),
            "text": _("After this the goods can be received and checked."),
        }
    return {
        "icon": "cash",
        "title": _("Give the money back"),
        "text": _("The goods are checked. Refund the customer, or close without a refund."),
    }


def _paid_back_total(status: str, parts: list[ReturnPartView]) -> Decimal | None:
    """The return's "Paid back", only when it says something the planned amounts do not."""
    done = [(p.paid_back, p.amount) for p in parts if p.paid_back is not None]
    if not done:
        return None
    total = sum((paid for paid, _ in done), Decimal("0.00"))
    planned = sum((p.amount for p in parts if p.kind != "credit"), Decimal("0.00"))
    short = status in (S.REFUNDED, S.CLOSED) and total != planned
    differs = any(paid != amount for paid, amount in done)
    return total if status == S.CLOSED or short or differs else None


def _part(
    row: ReturnPartView,
    number: str,
    *,
    closed: bool = False,
    state: str = "",
    unsent: bool = False,
) -> dict[str, Any]:
    """`state`: see `return_part_states`. `unsent`: a pending PayPal part with no attempt that
    counts (never reached PayPal). It gets "Send again" like a failed part, so the money cannot
    stay stuck; Drop needs `failed` (a refused Send again turns it failed) or a stranded part."""
    open_part = row.status in ("pending", "failed")
    matching = open_part and state == "matching"
    stranded = open_part and state == "stranded"
    failed = row.status == "failed"
    resend = (failed or (unsent and row.status == "pending")) and not (matching or stranded)
    label = str(texts.PART_STATUS_LABELS.get(row.status, row.status))
    return {
        "method": order_texts.method_label(row.method)
        if row.method
        else _("Written off (never paid)"),
        "reference": row.reference,
        "amount": row.amount,
        "paid_back": row.paid_back if closed or row.paid_back != row.amount else None,
        "status": {
            "label": _("Being matched") if matching else label,
            "kind": texts.PART_STATUS_CLASS.get("pending" if matching else row.status, ""),
        },
        "drop_reason": row.drop_reason,
        "unsent": unsent and row.status == "pending",
        "retry_url": url("return_part_retry", number, part_id=row.id) if resend else "",
        "drop_url": url("return_part_drop", number, part_id=row.id)
        if stranded or (failed and not matching)
        else "",
    }


def actions(status: str, *, owner: bool) -> dict[str, bool]:
    """Which buttons the detail page offers. The services decide again when one is used."""
    return {
        "approve": owner and status == S.REQUESTED,
        "receive": status == S.APPROVED,
        "reject": owner and status in (S.REQUESTED, S.APPROVED),
        "refund": owner and status == S.RECEIVED,
        "close": owner and status == S.RECEIVED,
    }


def detail(
    page: ReturnPage,
    *,
    owner: bool,
    states: Mapping[int, str] | None = None,
    unsent: frozenset[int] = frozenset(),
) -> dict[str, Any]:
    """The detail context. Money and refund parts are read from `page` for the owner only; the
    model row itself (which holds them) never reaches a template."""
    row = page.row
    number = row.number
    timeline = [
        {
            "label": order_texts.event_label(e["type"]),
            "at": e["at"],
            "who": e["user__full_name"] or "",
        }
        for e in reversed(page.timeline)
    ]
    doing = actions(row.status, owner=owner)
    context: dict[str, Any] = {
        "number": number,
        "status_raw": row.status,
        "status": pill(row.status),
        "reason": texts.reason_label(row.reason),
        "order_number": row.order.number,
        "order_url": reverse("portal:order_detail", kwargs={"number": row.order.number}),
        "channel": _("Counter") if row.order.channel == "store" else _("Online"),
        "customer": row.order.name,
        "delivered_at": row.order.delivered_at,
        "created_at": row.created_at,
        "pcs": page.pcs,
        "next": next_step(row.status, owner=owner),
        "steps": progress(
            row.status,
            was_approved=row.approved_at is not None,
            was_received=row.received_at is not None,
        ),
        "lines": [line(x) for x in page.lines],
        "customer_note": row.customer_note,
        "staff_note": row.staff_note,
        "exception_reason": row.exception_reason,
        "decision_reason": row.decision_reason,
        "timeline": timeline,
        "is_owner": owner,
        "do": doing,
        "has_bar": any(doing[k] for k in ("approve", "receive", "refund")),
        "has_menu": doing["reject"] or doing["close"],
        "parts": None,
        "money": None,
        "list_url": reverse("portal:return_list"),
        "approve_url": url("return_approve", number),
        "reject_url": url("return_reject", number),
        "receive_url": url("return_receive", number),
        "close_url": url("return_close", number),
        "refund_url": url("return_refund", number),
    }
    if owner:
        context["parts"] = [
            _part(
                p,
                number,
                closed=row.status == S.CLOSED,
                state=(states or {}).get(p.id, ""),
                unsent=p.id in unsent,
            )
            for p in page.parts or []
        ]
        context["money"] = {
            "goods_value": page.goods_value,
            "refund_total": page.refund_total,
            "paid_back": _paid_back_total(row.status, page.parts or []),
            "shipping_refund": page.shipping_refund,
            "adjust_reason": page.adjust_reason,
        }
    return context


def _amount(text: str) -> Decimal | None:
    try:
        value: Decimal | None = MoneyField(required=False).clean(text)
    except ValidationError:
        return None
    return value


def refund_form(
    page: ReturnPage,
    suggestion: RefundSuggestion,
    rows: list[payment_selectors.ReturnRefundRow],
    posted: QueryDict | None,
) -> dict[str, Any]:
    """The refund page. A fresh page shows the suggestion and the proposed split; `posted` (a
    refused form) keeps what was typed. The live sums of returns.js start from the same numbers."""
    number = page.row.number
    zero = Decimal("0.00")
    unpaid = max(suggestion.balance, zero)
    if posted is None:
        shipping = suggestion.shipping_allowed
        total: Decimal | None = suggestion.total
        total_text = f"{suggestion.total:.2f}"
        proposed = payment_selectors.propose(rows, suggestion.total - suggestion.credit_only)
    else:
        shipping = suggestion.shipping_allowed and bool(posted.get("shipping"))
        total_text = posted.get("total", "")
        total = _amount(total_text)
        proposed = {}
    allocations, allocated = [], zero
    for row in rows:
        pk = row.payment.pk
        if posted is None:
            value = f"{proposed[pk]:.2f}" if pk in proposed else ""
        else:
            value = posted.get(f"alloc_{pk}", "")
        allocated += _amount(value) or zero
        allocations.append(
            {
                "id": pk,
                "method": order_texts.method_label(row.method),
                "reference": row.payment.reference or row.payment.paypal_capture_id or "",
                "room": row.room,
                "value": value,
            }
        )
    expected = min(
        suggestion.goods_value + (suggestion.shipping_fee if shipping else zero),
        suggestion.max_total,
    )
    to_give = zero if total is None else total - min(total, unpaid)
    return {
        "number": number,
        "order_number": page.row.order.number,
        "money_url": reverse("portal:payments_order", kwargs={"number": page.row.order.number}),
        "pcs": page.pcs,
        "s": suggestion,
        "unpaid": unpaid,
        "overpaid": suggestion.balance < 0,
        # the order counts less as due than the goods (and fee) are worth
        "capped": suggestion.total != suggestion.goods_value + suggestion.shipping_fee,
        "shipping": shipping,
        "total": total_text,
        "reason_required": total is not None and total != expected,
        "rows": allocations,
        "allocated": allocated,
        "to_give": to_give,
        "mismatch": allocated != to_give,
        "has_paypal": any(r.method == "paypal" for r in rows),
        "adjust_reason": posted.get("adjust_reason", "") if posted else "",
        "note": posted.get("note", "") if posted else "",
        "back_url": url("return_detail", number),
        "action": url("return_refund", number),
    }
