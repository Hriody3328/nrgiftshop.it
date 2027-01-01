"""Display data for the order screens: badges, list rows, contact links, the detail sections.
Pure shaping of what the selectors return; no business rule and no cost data."""

import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode

from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Role, User
from apps.core.money import format_eur
from apps.fulfilment.models import ShipmentSource, ShipmentStatus
from apps.fulfilment.selectors import has_sendcloud_label, label_printable
from apps.orders import actions, return_selectors
from apps.orders import portal_selectors as ps
from apps.orders.models import Channel, Order, OrderStatus
from apps.orders.selectors import Balance, cancel_request_is_open
from apps.portal.payments.selectors import reason_text
from apps.portal.returns import present as return_present
from apps.portal.stock.texts import translate

from . import texts

ZERO = Decimal("0.00")
S = OrderStatus
PAGE_SIZES = (20, 30, 50, 100, 500)

# Actions that need more than a button: they open their own form in the action card.
_INPUT_ACTIONS = (actions.COLLECT,)
PRIMARY_ORDER = (actions.CONFIRM, actions.COLLECT, actions.DELIVER, actions.SHIP, actions.READY)

BADGE_LABELS = {
    "paid": _("Paid"),
    "unpaid": _("Unpaid"),
    "settled": _("Settled"),
    "overpaid": _("Overpaid"),
}


# the only statuses a held sale can be in before (or instead of) its delivery
_NOT_GIVEN = (
    OrderStatus.NEW,
    OrderStatus.CANCELLING,
    OrderStatus.CANCELLED,
    OrderStatus.EXPIRED,
)


def never_delivered(order: Order) -> bool:
    """A PayPal counter sale whose goods were never given (plan-024): held, expired or cancelled.
    Only a PayPal hold gives a store order a payment option."""
    return (
        order.channel == Channel.STORE
        and order.payment_option == "A"
        and order.delivered_at is None
        and order.status in _NOT_GIVEN
    )


def paypal_url(number: str) -> str:
    return reverse("portal:counter_paypal", kwargs={"number": number})


def paypal_open_url(number: str) -> str:
    """The counter page with this sale's PayPal QR open in its dialog (owner 2026-12-29)."""
    return reverse("portal:counter_sale") + f"?paypal={number}"


def current_user(request: HttpRequest) -> User:
    return request.user  # type: ignore[return-value]


def role_of(request: HttpRequest) -> str:
    return str(current_user(request).role)


def is_owner(request: HttpRequest) -> bool:
    return role_of(request) == Role.OWNER


def english() -> bool:
    return (get_language() or "it")[:2] == "en"


def pick(it: str, en: str) -> str:
    return (en or it) if english() else it


# --- payment badge ------------------------------------------------------------------------------
def payment_badge(total: Decimal, credits: Decimal, paid: Decimal) -> dict[str, str]:
    """`kind` (css class), `label` and, for a part payment, `amount` still due.
    Paid / Due € X / Unpaid / Settled (plus Overpaid, which the owner must correct)."""
    due = total - credits - paid
    state = Balance(total=total, credits=credits, paid=paid, paypal_net=ZERO).status
    if state == "partial":
        return {"kind": "warn", "label": gettext("Due"), "amount": due, "due": "1"}
    css = {"paid": "", "unpaid": "bad", "settled": "off", "overpaid": "warn"}[state]
    return {"kind": css, "label": str(BADGE_LABELS[state]), "amount": None, "due": ""}


# --- the list -----------------------------------------------------------------------------------
def _known_customer(order: Order) -> str:
    user = order.user if order.user_id is not None else None
    return str(
        order.name
        or (user.full_name or user.email if user is not None else "")
        or order.email
        or ""
    )


def customer_label(order: Order) -> str:
    """Who bought: the typed name, else the linked account's name or email, else the order email;
    a counter sale with none of them reads "Walk-in customer", an online order "—" (never empty
    on a counter row, never "N/A"). Needs `select_related("user")` (`annotate_list_extras`)."""
    name = _known_customer(order)
    if name:
        return name
    return gettext("Walk-in customer") if order.channel == Channel.STORE else ""


def list_row(order: Order) -> dict[str, Any]:
    """One row of the orders list. `order` carries the A1 annotations."""
    paid = getattr(order, "paid_sum", ZERO)
    credits = getattr(order, "credit_sum", ZERO)
    store = order.channel == Channel.STORE
    waiting = order.status == S.NEW and never_delivered(order)
    return {
        "paypal_url": paypal_open_url(order.number) if waiting else "",
        "number": order.number,
        "url": reverse("portal:order_detail", kwargs={"number": order.number}),
        "name": customer_label(order),
        "walk_in": store and not _known_customer(order),
        "pay_method": texts.method_label(getattr(order, "pay_method", "") or "") if store else "",
        "total": order.total,
        "badge": payment_badge(order.total, credits, paid),
        "created_at": order.created_at,
        "status": order.status,
        "status_label": str(texts.WAITING_PAYPAL) if waiting else texts.status_label(order.status),
        "status_class": texts.STATUS_CLASS.get(order.status, ""),
        "needs_review": order.needs_review,
        "request_open": cancel_request_is_open(order),
        "store": order.channel == Channel.STORE,
        "tax_free": texts.tax_free_label(getattr(order, "tax_free_state", None) or ""),
        "tax_free_class": texts.TAX_FREE_STATE_CLASS.get(
            getattr(order, "tax_free_state", None) or "", ""
        ),
        "method": texts.delivery_label(order.delivery_method or ""),
        "items": getattr(order, "item_count", 0),
        # inline Deliver: Shipped, nothing due and nothing overpaid, not held for review
        "can_deliver": (
            order.status == S.SHIPPED
            and order.total - credits - paid == ZERO
            and not order.needs_review
        ),
        "act_url": reverse("portal:order_act", kwargs={"number": order.number}),
    }


# --- contact links ------------------------------------------------------------------------------
def tel_href(phone: str) -> str:
    digits = re.sub(r"[^\d+]", "", phone or "")
    return f"tel:{digits}" if len(re.sub(r"\D", "", digits)) >= 6 else ""


def whatsapp_href(phone: str) -> str:
    """`https://wa.me/<digits>`; an Italian mobile written without the country code gets 39."""
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("3") and len(digits) in (9, 10):
        digits = "39" + digits
    return f"https://wa.me/{digits}" if len(digits) >= 8 else ""


def map_href(order: dict[str, Any]) -> str:
    parts = [
        order.get("addr_street") or "",
        " ".join(p for p in (order.get("addr_cap"), order.get("addr_city")) if p),
        order.get("addr_province") or "",
    ]
    text = ", ".join(p for p in parts if p)
    if not order.get("addr_street"):
        return ""
    return "https://www.google.com/maps/search/?" + urlencode(
        {"api": 1, "query": text}, quote_via=quote
    )


# --- the detail page ----------------------------------------------------------------------------
def _line(row: dict[str, Any]) -> dict[str, Any]:
    qty = row["qty"]
    return {
        "id": row["id"],
        "name": pick(row["product_name_it"], row.get("product_name_en") or ""),
        "variant": pick(row["variant_label_it"] or "", row.get("variant_label_en") or ""),
        "sku": row["sku"],
        "qty": qty,
        "unit": row["unit_price"],
        "total": row["unit_price"] * qty,
        "gift_wrap": row["gift_wrap"],
        "gift_note": row["gift_note"],
    }


def _who(page: ps.OrderPage, user_id: int | None) -> str:
    if user_id is None:
        return ""
    return page.actors.get(user_id, "")


def _event(page: ps.OrderPage, row: dict[str, Any]) -> dict[str, Any]:
    label = texts.event_label(row["type"])
    reason = translate(row["reason"]) if row["reason"] else ""
    if row["type"].startswith("tax_free_"):  # the reason is a choice key, not a sentence
        if row["reason"]:
            reason = str(texts.TAX_FREE_REASON_LABELS.get(row["reason"], row["reason"]))
        state = texts.tax_free_label((row.get("data") or {}).get("state", ""))
        if row["type"] == "tax_free_state" and state:
            label = f"{label}: {state}"
    number = (row.get("data") or {}).get("number")
    if number and "return" in row["type"]:
        label = f"{label} · {number}"
    return {"label": label, "who": _who(page, row["user_id"]), "at": row["at"], "reason": reason}


def _payment(page: ps.OrderPage, row: dict[str, Any]) -> dict[str, Any]:
    negative = row["kind"] in ("refund", "reversal")
    return {
        "kind": texts.kind_label(row["kind"]),
        "kind_class": "warn" if row["kind"] in ("refund", "reversal", "reinstatement") else "",
        "negative": negative,
        "amount": row["amount"],
        "method": texts.method_label(row["method"]),
        "reference": row["reference"] if row["method"] != "paypal" else "",
        "at": row["created_at"],
        "who": _who(page, row["recorded_by_id"]),
    }


def customer_card(order: dict[str, Any], obj: Order | None = None) -> dict[str, Any]:
    """`obj` (the order row, `user` loadable) lets the name follow `customer_label`'s fallback
    chain: typed name, linked account's name or email, order email, "Walk-in customer"."""
    phone = order.get("addr_phone") or order.get("phone") or ""
    pickup = order.get("delivery_method") == "pickup"
    address = (
        []
        if pickup
        else [
            x
            for x in (
                order.get("addr_recipient"),
                order.get("addr_street"),
                " ".join(p for p in (order.get("addr_cap"), order.get("addr_city")) if p)
                + (f" ({order['addr_province']})" if order.get("addr_province") else ""),
            )
            if x and x.strip()
        ]
    )
    return {
        "name": customer_label(obj) if obj is not None else order["name"],
        "email": order["email"],
        "phone": phone,
        "tel": tel_href(phone),
        "whatsapp": whatsapp_href(phone),
        "map": "" if pickup else map_href(order),
        "address": address,
        "notes": order.get("addr_notes") or "",
    }


def primary_action(available: frozenset[str]) -> str:
    for key in PRIMARY_ORDER:
        if key in available:
            return key
    return ""


def detail_context(
    page: ps.OrderPage,
    *,
    role: str,
    viewer: User,
    shipment: Any = None,
    tracking: Any = None,
) -> dict[str, Any]:
    """Everything the detail templates read. `shipment` / `tracking` come from fulfilment."""
    view = page.view
    order = view.order
    obj = page.order
    state = page.state(role=role, viewer=viewer, has_live_shipment=shipment is not None)
    available = actions.available_actions(state)
    warns = actions.warnings(state)
    bal = page.bal
    ledger = view.ledger
    primary = primary_action(available)
    label_ready = shipment is not None and has_sendcloud_label(shipment)
    pickup = order["delivery_method"] == "pickup"
    standard = order["delivery_method"] == "standard"
    if primary == actions.SHIP and standard and shipment is not None and not label_ready:
        # pending, problem or any other live shipment without a usable label: Ship would be a
        # dead link (the form is not shown); "Check again" / "Void label" are the next steps
        primary = ""
    # the sticky bar posts the button itself, or links to the form when the action needs input
    needs_form = (
        primary == actions.COLLECT
        or (primary == actions.SHIP and standard and not label_ready)
        or (primary == actions.DELIVER and pickup)
    )
    owner_view = role == Role.OWNER
    store = order["channel"] == Channel.STORE
    held = never_delivered(obj)
    waiting = held and order["status"] == S.NEW
    return {
        "held": held,
        "paypal_url": paypal_open_url(order["number"]) if waiting else "",
        # money on a sale that ended without the goods (balance can read 0): only a refund ends it
        "refund_due": held
        and order["status"] in (S.CANCELLING, S.CANCELLED, S.EXPIRED)
        and bal.paid > ZERO,
        "number": order["number"],
        "order": order,
        "status_label": str(texts.WAITING_PAYPAL)
        if waiting
        else texts.status_label(order["status"]),
        "status_class": texts.STATUS_CLASS.get(order["status"], ""),
        "badge": payment_badge(bal.total, bal.credits, bal.paid),
        "delivery_label": texts.delivery_label(order["delivery_method"] or ""),
        "option_label": "" if store else texts.option_label(order["payment_option"] or ""),
        "store": store,
        "customer": customer_card(order, obj),
        "undo_note": texts.COUNTER_UNDO_NOTE if store and not held else "",
        "verified": page.customer_verified,
        "lines": [_line(r) for r in view.lines],
        "has_gift": any(r["gift_wrap"] or r["gift_note"] for r in view.lines),
        "pcs": sum(r["qty"] for r in view.lines),  # the Products card chip
        "ledger": ledger,
        "payments": [_payment(page, r) for r in view.payments],
        "credits": [
            {"amount": c["amount"], "reason": c["reason"], "at": c["created_at"]}
            for c in view.credits
        ],
        "timeline": [_event(page, e) for e in reversed(view.events)],
        "review": {
            "on": order["needs_review"],
            "reason": reason_text(order["review_reason"]) if order["review_reason"] else "",
        },
        "cancel_req": {
            "open": page.request_open,
            "at": obj.cancel_requested_at,
            "text": obj.cancel_request_reason,
            "outcome": obj.cancel_request_outcome,
        },
        "in_flight": page.in_flight,
        "pin_blocked": page.pin_blocked,
        "overpaid": actions.needs_owner_correction(state),
        "actions": available,
        "warn_request": "cancel_request" in warns,
        "primary": primary,
        "primary_label": primary_label(primary, order, bal.balance, label_ready=label_ready),
        "ship_form": actions.SHIP in available and standard and shipment is None,
        "label_ready": label_ready,
        "primary_needs_form": needs_form,
        "balance": bal.balance,
        "show_pin": pickup,
        "own_order": state.is_own_order,
        "shipment": tracking,
        "has_shipment": shipment is not None,
        "is_owner": owner_view,
        "owner_actions": [
            {"key": k, "label": texts.action_label(k), "slug": k.replace("_", "-")}
            for k in (
                actions.SWITCH_TO_C,
                actions.RESET_PIN,
                actions.ABORT_CANCEL,
                actions.REMOVE_VERIFIED,
            )
            if k in available
        ]
        if owner_view
        else [],
        "owner_paid_actions": owner_view and bal.paid != ZERO,
        "created_at": order["created_at"],
        "status_raw": order["status"],
        "pin_version": obj.pin_version,
    }


def label_context(
    number: str, shipment: Any, tracking: Any, *, label_create: bool
) -> dict[str, Any]:
    """The Sendcloud label block of the detail page: `label` (None for no / a manual shipment)
    and the form URLs. `label_create` says the "Create label" form is offered."""
    kwargs = {"number": number}
    context: dict[str, Any] = {
        "label": None,
        "label_create": label_create,
        "label_url": reverse("portal:order_label", kwargs=kwargs),
        "label_pdf_url": reverse("portal:order_label_pdf", kwargs=kwargs),
        "label_void_url": reverse("portal:order_label_void", kwargs=kwargs),
        "label_lookup_url": reverse("portal:order_label_lookup", kwargs=kwargs),
    }
    if shipment is None or shipment.source != ShipmentSource.SENDCLOUD:
        return context
    status = shipment.status
    context["label"] = {
        "id": shipment.pk,
        "status": status,
        "pending": status == ShipmentStatus.LABEL_PENDING,
        "created": status == ShipmentStatus.LABEL_CREATED,
        "problem": status == ShipmentStatus.PROBLEM,
        "carrier_name": tracking.carrier_name if tracking else "",
        "tracking_number": shipment.tracking_number,
        "tracking_url": tracking.tracking_url if tracking else "",
        "status_text": shipment.carrier_status_text,
        "status_at": shipment.carrier_status_at,
        "printable": label_printable(shipment),
    }
    return context


def primary_label(
    key: str, order: dict[str, Any], balance: Decimal, *, label_ready: bool = False
) -> str:
    if not key:
        return ""
    if key == actions.SHIP and label_ready and order["delivery_method"] == "standard":
        return gettext("Mark shipped")
    if key == actions.COLLECT:
        return gettext("Collect %(amount)s & deliver") % {"amount": format_eur(balance)}
    if key == actions.SHIP and order["delivery_method"] == "express":
        return gettext("Out for delivery")
    return texts.action_label(key)


def owner_block(costs: dict[str, Any], lines: list[dict[str, Any]]) -> dict[str, Any]:
    """Cost and profit per line (owner only; `costs` comes from `owner_costs`)."""
    by_line = {r["order_line_id"]: r for r in costs["lines"]}
    rows = []
    for line in lines:
        c = by_line.get(line["id"])
        rows.append(
            {
                "name": line["name"],
                "variant": line["variant"],
                "cost": c["cost_total"] if c else None,
                "profit": c["profit"] if c else None,
                "mixed_vat": bool(c and c["cost_mixed_vat"]),
            }
        )
    return {
        "rows": rows,
        "profit_total": costs["profit_total"],
        "shipping_cost": costs["shipping_cost_to_shop"],
        "has_costs": bool(costs["lines"]),
        # plan-012: the finished returns and the profit left after them
        "returns": costs["returns"],
        "profit_net": costs["profit_net"],
    }


def returns_block(order: Order, events: list[dict[str, Any]]) -> dict[str, Any]:
    """The Returns card of the order page: its returns and whether a new one can start. Every
    return writes a `return_requested` event, so an order without one (`events` are already
    loaded) costs no extra query: it has no rows and, when delivered, every unit is left."""
    has_returns = any(e["type"] == "return_requested" for e in events)
    rows = [
        {
            "number": r.number,
            "url": reverse("portal:return_detail", kwargs={"number": r.number}),
            "status": return_present.pill(r.status),
            "pcs": r.pcs,
            "created_at": r.created_at,
        }
        for r in (return_selectors.order_returns(order.pk) if has_returns else [])
    ]
    if has_returns:
        startable = return_selectors.can_start_return(order)
    else:
        startable = order.status == OrderStatus.DELIVERED
    new_url = f"{reverse('portal:return_new')}?order={order.number}" if startable else ""
    return {"rows": rows, "new_url": new_url}


def activity_block(rows: list[Any]) -> list[dict[str, Any]]:
    """The owner's activity log rows (`owner_selectors.order_activity`) with readable actions."""
    return [
        {
            "actor": r.actor_name,
            "label": texts.activity_label(r.action),
            "at": r.at,
            "note": r.note,
        }
        for r in rows
    ]


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """[start, end) of a local (Europe/Rome) calendar day, DST-safe (two `make_aware` calls)."""
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), tz)
    end = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min), tz)
    return start, end
