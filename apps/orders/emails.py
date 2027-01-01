"""Order mails and the shop alert (plan-005 Build B2). Everything is only QUEUED through `notify`,
inside the caller's transaction: a rollback sends nothing and nothing here makes an HTTP call.

The customer link is `<SITE_URL>/<lang>/.../order/<number>/?t=<token>`; lifecycle mails carry no
token and point to the resend-link page instead. Contexts never hold cost or profit (V24).
"""

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db.models import Sum
from django.urls import NoReverseMatch, reverse
from django.utils import timezone, translation

from apps.accounts.models import Role, User
from apps.core.money import format_eur
from apps.core.privacy import ERASED_DOMAIN
from apps.notify import selectors as notify_selectors
from apps.notify.models import Channel
from apps.notify.services import notify
from apps.shop import selectors as shop_selectors

from . import details_selectors, hooks, pin, selectors
from .models import (
    RETURN_PAID_BACK,
    SHOP_FAULT,
    CustomerReturn,
    CustomerReturnLine,
    Order,
    OrderEvent,
    OrderLine,
    PaymentOption,
    ReturnOrigin,
    ReturnPartKind,
    ReturnPartStatus,
    ReturnRefund,
)
from .rules import WITHDRAWAL_DAYS

GUEST_PLACED_CAP = 3  # order_placed mails per email per 24 h for guest orders
CAP_WINDOW = timedelta(hours=24)

# OrderEvent.type -> template (the lifecycle mails; no token link)
LIFECYCLE_TEMPLATES = {
    "confirmed": "order_confirmed",
    "shipped": "order_shipped",
    "ready_for_pickup": "order_ready",
    "delivered": "order_delivered",
    "cancelled": "order_cancelled",
    "expired": "order_expired",
    "rejected": "order_rejected",
    "delivery_refused": "order_refused",
}


def _absolute(name: str, language: str, args: list[str] | None = None) -> str:
    with translation.override(language):
        path = reverse(f"storefront:{name}", args=args)
    return f"{settings.SITE_URL.rstrip('/')}{path}"


def account_url(language: str) -> str:
    """The customer's account home; the shop home while the account pages do not exist."""
    try:
        return _absolute("account", language)
    except NoReverseMatch:
        return settings.SITE_URL.rstrip("/") + "/"


def portal_order_url(order: Order) -> str:
    """The staff portal page of an order, for alerts. A string only: `orders` never imports the
    portal, so the path is written out here."""
    return f"{settings.SITE_URL.rstrip('/')}/portal/orders/{order.number}/"


def portal_return_url(number: str) -> str:
    """The staff portal page of a return, for alerts (same rule as `portal_order_url`)."""
    return f"{settings.SITE_URL.rstrip('/')}/portal/returns/{number}/"


def _tracking_url(order: Order, raw_token: str) -> str:
    return f"{_absolute('order', order.language, [order.number])}?t={raw_token}"


def _lines(order: Order, *, gift_notes: bool) -> list[dict[str, Any]]:
    en = order.language == "en"
    rows = []
    for ln in OrderLine.objects.filter(order_id=order.pk):
        name = (ln.product_name_en if en else "") or ln.product_name_it
        label = (ln.variant_label_en if en else "") or ln.variant_label_it
        row: dict[str, Any] = {
            "name": f"{name} ({label})" if label else name,
            "qty": ln.qty,
            "total": format_eur(ln.unit_price * ln.qty),
        }
        if gift_notes and ln.gift_note:
            row["gift_note"] = ln.gift_note  # escaped by the template, never marked safe
        rows.append(row)
    return rows


def _payment_text(order: Order, *, en: bool) -> str:
    pickup = order.delivery_method == "pickup"
    if order.payment_option == PaymentOption.A:
        return "PayPal, paid in full online" if en else "PayPal, importo intero online"
    if en:
        later = "at pickup" if pickup else "on delivery"
    else:
        later = "al ritiro" if pickup else "alla consegna"
    if order.payment_option == PaymentOption.B:
        deposit = format_eur(order.deposit_amount)
        if order.deposit_amount >= order.total:
            return f"{deposit} with PayPal" if en else f"{deposit} con PayPal"
        rest = format_eur(order.total - order.deposit_amount)
        if en:
            return f"deposit {deposit} with PayPal, {rest} {later}"
        return f"acconto {deposit} con PayPal, {rest} {later}"
    money = selectors.balance(order)  # a deposit order switched to pay-later holds money already
    if money.paid > 0:
        paid, rest = format_eur(money.paid), format_eur(max(money.balance, Decimal(0)))
        if en:
            return f"{paid} already paid, {rest} {later}"
        return f"{paid} già pagati, {rest} {later}"
    return f"{format_eur(order.total)} {later}"


DELIVERY_NAMES = {  # method -> (English, Italian)
    "standard": ("standard delivery", "spedizione standard"),
    "express": ("express delivery", "consegna express"),
    "pickup": ("pickup in the shop", "ritiro in negozio"),
}


def _summary(order: Order) -> dict[str, Any]:
    """The contract on a durable medium (Consumer Code art. 51): prices, payment, delivery, the
    right of withdrawal and who sells. Amounts are ready-made text; no cost, no staff text."""
    en = order.language == "en"
    shop = shop_selectors.get_settings()
    city = " ".join(p for p in (order.addr_cap, order.addr_city) if p)
    if city and order.addr_province:
        city = f"{city} ({order.addr_province})"
    pickup = order.delivery_method == "pickup"
    address = [] if pickup else [order.addr_recipient or order.name, order.addr_street, city]
    lines = OrderLine.objects.filter(order_id=order.pk).select_related("variant__product")
    final = [
        (ln.product_name_en if en else "") or ln.product_name_it
        for ln in lines
        if not ln.variant.product.returnable
    ]
    can_return = len(final) < len(lines)
    window = shop.return_window_days
    vat = f"P.IVA {shop.vat_number}" if shop.vat_number else ""
    seller = [shop.legal_name, *_shop_lines(), vat, shop.email, shop.phone]
    names = DELIVERY_NAMES.get(order.delivery_method or "", ("", ""))
    return {
        "subtotal": format_eur(order.subtotal),
        "discount": format_eur(order.coupon_discount) if order.coupon_discount else "",
        "shipping": format_eur(order.shipping_fee) if order.shipping_fee else "",
        "total": format_eur(order.total),
        "payment": _payment_text(order, en=en),
        "delivery": names[0] if en else names[1],
        "address": [line for line in address if line],
        "withdraw_days": WITHDRAWAL_DAYS if can_return else 0,
        # the shop's own longer offer, kept apart from the legal right
        "extra_days": window if can_return and window > WITHDRAWAL_DAYS else 0,
        "final": list(dict.fromkeys(final)),
        "seller": [line for line in dict.fromkeys(seller) if line],
        "contact_url": _absolute("contact", order.language),
        "terms_url": _absolute("terms", order.language),
    }


def _base_context(order: Order) -> dict[str, Any]:
    return {
        "number": order.number,
        "name": order.name,
        "total": str(order.total),
        "delivery": order.delivery_method,
        "option": order.payment_option,
        "coupon_code": order.coupon_code,
        "coupon_discount": str(order.coupon_discount),
        "link_url": _absolute("order_link", order.language),
    }


def _email_of(order: Order) -> str:
    email = (order.email or "").strip().lower()
    return "" if email.endswith(ERASED_DOMAIN) else email


def _queue(order: Order, template: str, context: dict[str, Any], dedupe_key: str) -> None:
    to = _email_of(order)
    if not to:
        return
    notify(
        template=template,
        channel=Channel.EMAIL,
        to_address=to,
        context=context,
        language=order.language,
        dedupe_key=dedupe_key,
    )


def queue_customer_mail(
    order: Order, template: str, context: dict[str, Any], dedupe_key: str
) -> None:
    """Queue one customer mail (a no-op for an erased or empty address). Public so other apps
    (fulfilment) queue through the same path as the lifecycle mails."""
    _queue(order, template, context, dedupe_key)


def order_placed(
    order: Order, raw_token: str, *, dedupe_key: str | None = None, cap: bool = True
) -> None:
    """The "we got your order" mail with the tracking link. No gift note (O16). A guest gets at
    most 3 of these per email per 24 h (`cap=False` skips the cap: a paid deposit is never spam);
    past the cap the mail is skipped and the order stands."""
    to = _email_of(order)
    if not to:
        return
    if cap and order.user_id is None:
        since = timezone.now() - CAP_WINDOW
        if notify_selectors.recent_count("order_placed", to, since) >= GUEST_PLACED_CAP:
            return
    deposit = order.payment_option == PaymentOption.B
    context = {
        **_base_context(order),
        "url": _tracking_url(order, raw_token),
        "deposit": str(order.deposit_amount) if deposit else "",
        "lines": _lines(order, gift_notes=False),
        "summary": _summary(order),
    }
    _queue(order, "order_placed", context, dedupe_key or f"order-{order.pk}-placed")


def order_link(order: Order, raw_token: str) -> None:
    """The resend-link mail: a fresh tracking link."""
    context = {**_base_context(order), "url": _tracking_url(order, raw_token)}
    _queue(order, "order_link", context, f"order-{order.pk}-link-{order.access_token_hash[:16]}")


def new_order_alert(order: Order) -> None:
    """Telegram (email fallback inside notify) to every active owner and staff member."""
    context = {
        "number": order.number,
        "name": order.name,
        "total": str(order.total),
        "option": order.payment_option,
        "delivery": order.delivery_method,
        "coupon_code": order.coupon_code,
        "coupon_discount": str(order.coupon_discount),
        "items": sum(ln.qty for ln in OrderLine.objects.filter(order_id=order.pk)),
        "url": portal_order_url(order),
    }
    for user in User.objects.filter(role__in=[Role.OWNER, Role.STAFF], is_active=True):
        notify(
            template="order_new_alert",
            channel=Channel.TELEGRAM,
            user=user,
            context=context,
            dedupe_key=f"order-{order.pk}-alert-{user.pk}",
        )


def cancel_declined(order: Order) -> None:
    """The neutral "your order goes ahead" mail after staff declined a cancel request. It never
    carries the staff text (that stays on the timeline)."""
    _queue(
        order, "order_cancel_declined", _base_context(order), f"order-{order.pk}-cancel-declined"
    )


def _told(order: Order) -> bool:
    """Lifecycle mails only reach a customer who was told about the order: option C, a confirmed
    order, or a B order that holds its deposit. An unpaid A/B order stays silent (V30)."""
    return bool(
        order.payment_option == PaymentOption.C
        or order.confirmed_at is not None
        or OrderEvent.objects.filter(order_id=order.pk, type="deposit_received").exists()
    )


def _fresh_token(order: Order) -> str:
    from .services import access

    raw = access.rotate_token(order.pk)
    order.refresh_from_db(fields=["access_token_hash", "token_expires_at", "pin_version"])
    return raw


RETURN_MAILS = ("return_requested", "return_approved", "return_rejected", "return_refunded")


def _shop_lines() -> list[str]:
    s = shop_selectors.get_settings()
    city = " ".join(p for p in (s.address_cap, s.address_city) if p)
    if city and s.address_province:
        city = f"{city} ({s.address_province})"
    return [line for line in (s.shop_name, s.address_street, city) if line]


def _return_mail(order: Order, event: OrderEvent) -> None:
    """One mail per step of a return, read from the row (never from the event)."""
    ret = CustomerReturn.objects.filter(pk=event.data.get("return_id"), order_id=order.pk).first()
    if ret is None:
        return
    kind = event.type.removeprefix("return_")
    if kind == "requested" and ret.origin != ReturnOrigin.CUSTOMER:
        return  # the shop wrote it: the customer hears about it when it is approved
    en = order.language == "en"
    items = []
    rows = CustomerReturnLine.objects.filter(customer_return_id=ret.pk).select_related("order_line")
    for ln in rows.order_by("position", "id"):
        sold = ln.order_line
        name = (sold.product_name_en if en else "") or sold.product_name_it
        label = (sold.variant_label_en if en else "") or sold.variant_label_it
        qty = ln.qty if ln.qty_restock is None else ln.qty_restock + (ln.qty_damaged or 0)
        if qty:
            items.append({"name": f"{name} ({label})" if label else name, "qty": qty})
    context = {**_base_context(order), "return_number": ret.number, "items": items}
    if kind == "approved":
        context["shop_address"] = _shop_lines()
        context["shop_fault"] = ret.reason in SHOP_FAULT
    elif kind == "rejected":
        context["reason"] = ret.decision_reason
    elif kind == "refunded":
        sums = dict(
            ReturnRefund.objects.filter(
                customer_return_id=ret.pk, status=ReturnPartStatus.COMPLETED
            )
            .values_list("kind")
            .order_by()
            .annotate(s=Sum(RETURN_PAID_BACK))
        )
        paypal = sums.get(ReturnPartKind.PAYPAL)
        in_shop = sums.get(ReturnPartKind.MANUAL)
        context["paypal_amount"] = str(paypal) if paypal else ""
        context["shop_amount"] = str(in_shop) if in_shop else ""
    _queue(order, f"order_return_{kind}", context, f"order-{order.pk}-return-{ret.pk}-{kind}")


def on_event(order: Order, event: OrderEvent) -> None:
    """The `hooks.register_on_event` handler: queue the customer mail for one timeline row."""
    if order.channel != "online" or not _email_of(order):
        return
    kind = event.type
    if kind in RETURN_MAILS:
        _return_mail(order, event)
        return
    if kind == "auto_confirmed":
        raw = _fresh_token(order)
        context = {
            **_base_context(order),
            "url": _tracking_url(order, raw),
            "lines": _lines(order, gift_notes=True),
            "summary": _summary(order),
            **hooks.fire_mail_extras(order, event),
        }
        _queue(order, "order_confirmed", context, f"order-{order.pk}-{kind}-{event.pk}")
        new_order_alert(order)
        return
    if kind == "deposit_received":
        raw = _fresh_token(order)
        order_placed(order, raw, dedupe_key=f"order-{order.pk}-{kind}-{event.pk}", cap=False)
        return
    if kind == "details_edited":
        # field names only, never the values; the key is per event (plan-022 R1-6)
        pick = 0 if order.language == "en" else 1  # (English, Italian)
        labels = [
            details_selectors.FIELD_LABELS[f][pick]
            for f in event.data.get("fields", [])
            if f in details_selectors.FIELD_LABELS
        ]
        context = {**_base_context(order), "fields": labels}
        _queue(order, "order_details_changed", context, f"order-{order.pk}-{kind}-{event.pk}")
        return
    if kind == "cancel_requested":
        # customer-initiated, so it is answered even when `_told` would keep the order silent (R12)
        context = {**_base_context(order), **hooks.fire_mail_extras(order, event)}
        _queue(order, "order_cancel_requested", context, f"order-{order.pk}-{kind}")
        return
    template = LIFECYCLE_TEMPLATES.get(kind)
    asked = kind == "cancelled" and order.cancel_requested_at is not None
    if template is None or not (asked or _told(order)):
        return
    context = _base_context(order)
    if kind == "confirmed":
        context["lines"] = _lines(order, gift_notes=True)
        context["summary"] = _summary(order)
    key = f"order-{order.pk}-{kind}-{event.pk}"
    if kind == "ready_for_pickup":
        context["pin"] = (
            pin.pin_for(order.pk, order.pin_version) if order.delivery_method == "pickup" else ""
        )
        key = f"order-{order.pk}-{kind}-{order.pin_version}"
    context.update(hooks.fire_mail_extras(order, event))
    _queue(order, template, context, key)
