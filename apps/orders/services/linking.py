"""Linking guest orders to a customer account (plan-007 F15, S07, R2, R11, R23).

On a login, online guest orders whose email equals the account's Google-verified email join the
account. Idempotent (a linked order is no longer a guest order), bounded (200 per call, 24
months), audited with a count only. Verified is granted only under the R2 conditions: a blind
grant would reopen pay-later (option C) after a refusal or chargeback on a guest order.
"""

from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.selectors import verified_login_email
from apps.audit.models import ActivityLog
from apps.audit.services import log_activity

from ..models import Order, OrderStatus, Payment
from ..selectors import balance
from ._common import add_event
from .handlers import grant_for_delivered_order
from .placement import lock_placement_keys

ORDER_LINK_BATCH = 200
ORDER_LINK_MAX_AGE = timedelta(days=730)  # 24 months: a recycled address sees no old orders


def _blocked_reason(user: User) -> str:
    """Why Verified must not be granted at link time (empty = allowed). R2 conditions 1 and 2."""
    reversal = Payment.objects.filter(order_id=OuterRef("pk"), kind="reversal")
    bad = (
        Order.objects.filter(user_id=user.pk)
        .filter(Q(status=OrderStatus.DELIVERY_REFUSED) | Q(needs_review=True) | Exists(reversal))
        .exists()
    )
    if bad:
        return "bad_order_history"
    revoked = ActivityLog.objects.filter(
        action="customer.verified_revoked", object_type="accounts.user", object_id=str(user.pk)
    ).exists()
    return "verified_revoked" if revoked else ""


def _grant_for_linked(user: User, order_ids: list[int]) -> None:
    """R2: grant (never revoke) for a linked order that is delivered with real money paid. A
    partial return keeps goods and money, so it counts; a fully returned order does not."""
    delivered = list(
        Order.objects.filter(
            pk__in=order_ids,
            status__in=(OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED),
        ).order_by("id")
    )
    if not delivered:
        return
    reason = _blocked_reason(user)
    if reason:
        log_activity(
            "customer.verified_link_skipped", obj=user, actor=None, data={"reason": reason}
        )
        return
    for order in delivered:
        if balance(order).paid > 0 and grant_for_delivered_order(order):
            return


def link_guest_orders(user: User) -> int:
    """Attach online guest orders with the account's verified email. Returns how many were
    attached now (0 when nothing to do, the account is not eligible, or all are linked)."""
    if verified_login_email(user) is None:
        return 0
    with transaction.atomic():
        # step 0: the same advisory keys as placement / erasure, so an erasure cannot interleave
        lock_placement_keys(user_id=user.pk, emails=[user.email])
        fresh = User.objects.filter(pk=user.pk).first()
        email = verified_login_email(fresh) if fresh is not None else None  # R11
        if fresh is None or email is None:
            return 0
        rows = list(
            Order.objects.select_for_update()
            .filter(
                user__isnull=True,
                channel="online",
                email=email,
                created_at__gte=timezone.now() - ORDER_LINK_MAX_AGE,
            )
            .order_by("id")[:ORDER_LINK_BATCH]
        )
        if not rows:
            return 0
        ids = [o.pk for o in rows]
        Order.objects.filter(pk__in=ids).update(user_id=fresh.pk)
        for order in rows:
            order.user_id = fresh.pk
            add_event(order, "account_linked")
        log_activity("customer.orders_linked", obj=fresh, actor=None, data={"count": len(ids)})
        _grant_for_linked(fresh, ids)
        return len(ids)
