"""Coupons (plan-011): the coupon, what it targets, who it is for, and each use of it.

Data and DB constraints only; the rules live in `rules.py`, writes in `services/`, reads in
`selectors.py`. `updated_at` is a stamp the services set explicitly (no `auto_now`, no
`QuerySet.update()` on Coupon): the order fingerprint and the stale-edit guard compare it.
"""

import re
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Upper
from django.utils import timezone

CODE_PATTERN = r"^[A-Z0-9][A-Z0-9-]{2,39}$"
CODE_RE = re.compile(CODE_PATTERN)
MAX_VALUE = 10**8  # exclusive: numeric(10, 2)


class CouponStatus(models.TextChoices):
    ACTIVE = "active"
    PAUSED = "paused"


class CouponKind(models.TextChoices):
    PERCENT = "percent"
    AMOUNT = "amount"
    FREE_SHIPPING = "free_shipping"


class AppliesTo(models.TextChoices):
    ALL = "all"
    CATEGORIES = "categories"
    PRODUCTS = "products"


class TargetMode(models.TextChoices):
    INCLUDE = "include"
    EXCLUDE = "exclude"


class UseState(models.TextChoices):
    RESERVED = "reserved"
    RELEASED = "released"
    CONSUMED = "consumed"


LIVE_STATES = (UseState.RESERVED, UseState.CONSUMED)  # a use "counts" in these states (K10)


def _money() -> models.DecimalField:
    return models.DecimalField(max_digits=10, decimal_places=2)


class Coupon(models.Model):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    text_it = models.CharField(max_length=160, blank=True)
    text_en = models.CharField(max_length=160, blank=True)
    status = models.CharField(
        max_length=6, choices=CouponStatus.choices, default=CouponStatus.ACTIVE
    )
    kind = models.CharField(max_length=13, choices=CouponKind.choices)
    value = _money()
    max_discount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    min_subtotal = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    applies_to = models.CharField(max_length=10, choices=AppliesTo.choices, default=AppliesTo.ALL)
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    max_uses_per_customer = models.PositiveIntegerField(null=True, blank=True, default=1)
    personal = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)  # the stamp (K16, K25); set by services

    class Meta:
        indexes = [models.Index(fields=["status", "ends_at"], name="mkt_coupon_status_end")]
        constraints = [
            models.CheckConstraint(condition=Q(code=Upper("code")), name="mkt_coupon_code_upper"),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN), name="mkt_coupon_code_format"
            ),
            models.CheckConstraint(
                condition=Q(ends_at__isnull=True) | Q(ends_at__gt=F("starts_at")),
                name="mkt_coupon_window",
            ),
            models.CheckConstraint(
                condition=Q(min_subtotal__isnull=True) | Q(min_subtotal__gte=0),
                name="mkt_coupon_min_ok",
            ),
            models.CheckConstraint(
                condition=Q(max_uses__isnull=True) | Q(max_uses__gte=1), name="mkt_coupon_uses_ok"
            ),
            models.CheckConstraint(
                condition=Q(max_uses_per_customer__isnull=True) | Q(max_uses_per_customer__gte=1),
                name="mkt_coupon_per_cust_ok",
            ),
            models.CheckConstraint(  # K3
                condition=(
                    Q(
                        kind=CouponKind.PERCENT,
                        value__gte=Decimal("0.01"),
                        value__lte=100,
                    )
                    & (Q(max_discount__isnull=True) | Q(max_discount__gt=0))
                )
                | Q(kind=CouponKind.AMOUNT, value__gt=0, max_discount__isnull=True)
                | Q(kind=CouponKind.FREE_SHIPPING, value=0, max_discount__isnull=True),
                name="mkt_coupon_kind_value",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class CouponTarget(models.Model):
    """One include / exclude entry: a category or a product (exactly one of the two)."""

    coupon = models.ForeignKey(Coupon, on_delete=models.CASCADE, related_name="targets")
    mode = models.CharField(max_length=7, choices=TargetMode.choices)
    category = models.ForeignKey(
        "catalogue.Category", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    product = models.ForeignKey(
        "catalogue.Product", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(category__isnull=False) & Q(product__isnull=True))
                | (Q(category__isnull=True) & Q(product__isnull=False)),
                name="mkt_target_one_of",
            ),
            models.UniqueConstraint(
                fields=["coupon", "mode", "category"],
                condition=Q(category__isnull=False),
                name="mkt_target_uniq_category",
            ),
            models.UniqueConstraint(
                fields=["coupon", "mode", "product"],
                condition=Q(product__isnull=False),
                name="mkt_target_uniq_product",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.mode} {self.category_id or self.product_id}"


class CouponRecipient(models.Model):
    """Who a personal coupon is for: an account, an email key, or both (Q5). `email_key` is
    plaintext PII and is deleted on erasure (privacy section `marketing`)."""

    coupon = models.ForeignKey(Coupon, on_delete=models.CASCADE, related_name="recipients")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
    )
    email_key = models.CharField(max_length=254, blank=True)

    class Meta:
        indexes = [models.Index(fields=["coupon", "user"], name="mkt_recipient_user")]
        constraints = [
            models.CheckConstraint(
                condition=Q(user__isnull=False) | ~Q(email_key=""), name="mkt_recipient_who"
            ),
            models.UniqueConstraint(
                fields=["coupon", "email_key"],
                condition=~Q(email_key=""),
                name="mkt_recipient_uniq_email",
            ),
        ]

    def __str__(self) -> str:
        return f"recipient of coupon {self.coupon_id}"


class CouponUse(models.Model):
    """One reservation of a coupon by an order. Never deleted (PROTECT both ways). No plaintext
    email: `email_hash` is a salted HMAC of the email key (D6), written once and never rewritten,
    so "one per customer" survives an account erasure."""

    coupon = models.ForeignKey(Coupon, on_delete=models.PROTECT, related_name="uses")
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="coupon_use"
    )  # K13: one coupon per order
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    email_hash = models.CharField(max_length=64, blank=True)
    state = models.CharField(max_length=8, choices=UseState.choices, default=UseState.RESERVED)
    discount = _money()
    shipping_waived = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    reserved_at = models.DateTimeField(default=timezone.now)
    released_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["coupon", "state"], name="mkt_use_coupon_state"),
            models.Index(
                fields=["coupon", "user"],
                condition=Q(state__in=["reserved", "consumed"]),
                name="mkt_use_live_user",
            ),
            models.Index(
                fields=["coupon", "email_hash"],
                condition=Q(state__in=["reserved", "consumed"]),
                name="mkt_use_live_hash",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(state__in=["reserved", "released", "consumed"]),
                name="mkt_use_state_ok",
            ),
            models.CheckConstraint(
                condition=Q(discount__gte=0) & Q(shipping_waived__gte=0), name="mkt_use_amounts_ok"
            ),
            models.CheckConstraint(
                condition=(
                    Q(state="reserved", released_at__isnull=True, consumed_at__isnull=True)
                    | Q(state="released", released_at__isnull=False, consumed_at__isnull=True)
                    | Q(state="consumed", consumed_at__isnull=False, released_at__isnull=True)
                ),
                name="mkt_use_timestamps",
            ),
        ]

    def __str__(self) -> str:
        return f"use of coupon {self.coupon_id} by order {self.order_id}"


# Offers live in `offer_models.py` (plan-010); re-exported so `apps.marketing.models` stays the one
# place Django collects models from.
from .offer_models import (  # noqa: E402,F401
    DiscountType,
    Offer,
    OfferLine,
    OfferUse,
    OfferUseState,
)
