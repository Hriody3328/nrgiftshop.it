"""Coupon-use reservation (plan-011 K16-K19), called by `CouponProvider`.

`reserve` runs inside `place_order` / the counter sale at lock step 5 (after stock): it locks the
Coupon row, re-checks everything and inserts the reserved use. `release` and `consume` never lock
the Coupon (one UPDATE each, idempotent), so they cannot deadlock with an edit.
"""

import logging
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.orders.errors import CouponRefused, Msg, PriceChanged
from apps.orders.pricing import CustomerRef, Quote

from .. import rules
from ..facts import build_facts
from ..identity import email_hash, email_key
from ..models import Coupon, CouponUse, UseState

logger = logging.getLogger(__name__)


def _customer_of(order: Any) -> CustomerRef:
    """Identity of the order's buyer: account (and its email) and the order email. A counter sale
    without a linked customer is the empty ref (nobody, K20)."""
    emails: list[str] = []
    user = order.user if order.user_id is not None else None
    if user is not None and user.email:
        emails.append(user.email.strip().lower())
    if order.email:
        emails.append(order.email.strip().lower())
    return CustomerRef(user_id=order.user_id, emails=tuple(dict.fromkeys(emails)))


def reserve(order: Any, quote: Quote) -> None:
    """K16. No coupon on the quote: nothing to do. Any failure raises `CouponRefused(code=...)`
    (or `PriceChanged` for an edited coupon) and the caller's transaction rolls back."""
    if not quote.coupon_code:
        return
    try:
        coupon = Coupon.objects.select_for_update().get(code=quote.coupon_code)
    except Coupon.DoesNotExist:
        raise CouponRefused(code=rules.INVALID) from None
    if coupon.updated_at.isoformat() != quote.coupon_stamp:
        raise PriceChanged(Msg(gettext_noop("Prices or availability changed. Please check again.")))
    customer = _customer_of(order)
    facts = build_facts(coupon, customer, with_targets=False)
    error = rules.gate_error(facts, timezone.now(), final=True)
    if error:
        raise CouponRefused(code=error)
    # `email_hash` follows the order email, else the buyer's account email (counter sale).
    key = email_key(order.email) or (email_key(customer.emails[0]) if customer.emails else "")
    CouponUse.objects.create(
        coupon=coupon,
        order_id=order.pk,
        user_id=order.user_id,
        email_hash=email_hash(key),
        state=UseState.RESERVED,
        discount=quote.coupon_discount,
        shipping_waived=quote.coupon_shipping_waived,
    )


def release(order: Any) -> int:
    """K17: reserved -> released, idempotent. Returns the number of rows changed."""
    if not order.coupon_code:
        return 0
    return CouponUse.objects.filter(order_id=order.pk, state=UseState.RESERVED).update(
        state=UseState.RELEASED, released_at=timezone.now()
    )


def consume(order: Any) -> int:
    """K18: reserved -> consumed, idempotent, whatever happened to the coupon since. A missing
    reservation is logged and never blocks the delivery."""
    if not order.coupon_code:
        return 0
    with transaction.atomic():
        changed = CouponUse.objects.filter(order_id=order.pk, state=UseState.RESERVED).update(
            state=UseState.CONSUMED, consumed_at=timezone.now()
        )
        if not changed and not CouponUse.objects.filter(order_id=order.pk).exists():
            logger.warning("marketing.coupon_use_missing order=%s", order.pk)
    return changed
