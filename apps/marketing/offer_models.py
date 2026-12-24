"""Offers (plan-010): the offer, its discounted variants, and each reservation of offer qty.

Data and DB constraints only; the rules live in `offer_rules.py`, writes in `services/offers.py`
and `services/offer_uses.py`, reads in `offer_selectors.py`. `updated_at` is a stamp the services
set explicitly (no `auto_now`): the order fingerprint and the stale-edit guard compare it.
Counters on `OfferLine` change only under the row lock, through `services/offer_uses.py`.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Func, Q
from django.utils import timezone

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
MAX_DISCOUNT_VALUE = 10**8  # exclusive: numeric(10, 2)


class DiscountType(models.TextChoices):
    PERCENT = "pct"
    AMOUNT = "amount"
    FIXED = "fixed"


class OfferUseState(models.TextChoices):
    RESERVED = "reserved"
    RELEASED = "released"
    CONSUMED = "consumed"


class TsTzRange(Func):
    """`tstzrange(a, b)` with the default `[)` bounds, as the window of a line (OF1)."""

    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


def offer_image_path(instance: "Offer", filename: str) -> str:
    """A random name: a banner URL cannot be guessed from the offer (the upload name is dropped)."""
    return f"offers/banner-{uuid.uuid4().hex}.webp"


class Offer(models.Model):
    slug = models.CharField(max_length=60, unique=True)
    title_it = models.CharField(max_length=120)
    title_en = models.CharField(max_length=120)
    subtitle_it = models.CharField(max_length=160, blank=True)
    subtitle_en = models.CharField(max_length=160, blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    priority = models.SmallIntegerField(default=0)
    max_qty_per_order = models.PositiveIntegerField(null=True, blank=True)
    hide_when_sold_out = models.BooleanField(default=False)
    banner_desktop = models.ImageField(
        upload_to=offer_image_path, max_length=200, null=True, blank=True
    )
    banner_mobile = models.ImageField(
        upload_to=offer_image_path, max_length=200, null=True, blank=True
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)  # the stamp; set by services

    class Meta:
        indexes = [models.Index(fields=["starts_at", "ends_at"], name="mkt_offer_window")]
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")), name="mkt_offer_window_ok"
            ),
            models.CheckConstraint(
                condition=Q(max_qty_per_order__isnull=True) | Q(max_qty_per_order__gte=1),
                name="mkt_offer_max_qty_ok",
            ),
            models.CheckConstraint(
                condition=Q(slug__regex=SLUG_PATTERN), name="mkt_offer_slug_format"
            ),
        ]

    def __str__(self) -> str:
        return self.slug


class OfferLine(models.Model):
    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name="lines")
    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="offer_lines"
    )
    product = models.ForeignKey(  # copied from the variant at save (A4)
        "catalogue.Product", on_delete=models.PROTECT, related_name="offer_lines"
    )
    discount_type = models.CharField(max_length=6, choices=DiscountType.choices)
    value = models.DecimalField(max_digits=10, decimal_places=2)
    offer_qty = models.PositiveIntegerField()
    reserved_qty = models.PositiveIntegerField(default=0)
    sold_qty = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField()  # copied from the offer (OF6, A13)
    ends_at = models.DateTimeField()
    updated_at = models.DateTimeField(default=timezone.now)  # the stamp (OF13); set by services

    class Meta:
        indexes = [models.Index(fields=["variant", "ends_at"], name="mkt_offerline_variant_end")]
        constraints = [
            models.UniqueConstraint(fields=["offer", "variant"], name="mkt_offerline_uniq_variant"),
            models.CheckConstraint(
                condition=Q(discount_type__in=["pct", "amount", "fixed"]),
                name="mkt_offerline_type_ok",
            ),
            models.CheckConstraint(
                condition=Q(value__gt=0)
                & (Q(discount_type__in=["amount", "fixed"]) | Q(value__lte=Decimal("99.99"))),
                name="mkt_offerline_value_ok",
            ),
            models.CheckConstraint(condition=Q(offer_qty__gte=1), name="mkt_offerline_qty_ok"),
            models.CheckConstraint(
                condition=Q(reserved_qty__gte=0, sold_qty__gte=0)
                & Q(reserved_qty__lte=F("offer_qty") - F("sold_qty")),
                name="mkt_offerline_counters_ok",
            ),
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")), name="mkt_offerline_window_ok"
            ),
            ExclusionConstraint(  # OF5: a variant is in one offer at a time
                name="mkt_offerline_no_variant_overlap",
                expressions=[
                    ("variant", RangeOperators.EQUAL),
                    (TsTzRange("starts_at", "ends_at"), RangeOperators.OVERLAPS),
                ],
            ),
            ExclusionConstraint(  # A4: a product is in one offer at a time
                name="mkt_offerline_no_product_overlap",
                expressions=[
                    ("product", RangeOperators.EQUAL),
                    (TsTzRange("starts_at", "ends_at"), RangeOperators.OVERLAPS),
                    ("offer", RangeOperators.NOT_EQUAL),
                ],
            ),
        ]

    def __str__(self) -> str:
        return f"offer {self.offer_id} variant {self.variant_id}"

    @property
    def left(self) -> int:
        return self.offer_qty - self.reserved_qty - self.sold_qty


class OfferUse(models.Model):
    """The offer qty one order line holds. Never deleted (PROTECT both ways)."""

    offer_line = models.ForeignKey(OfferLine, on_delete=models.PROTECT, related_name="uses")
    order_line = models.OneToOneField(
        "orders.OrderLine", on_delete=models.PROTECT, related_name="offer_use"
    )
    qty = models.PositiveIntegerField()
    state = models.CharField(
        max_length=8, choices=OfferUseState.choices, default=OfferUseState.RESERVED
    )
    reserved_at = models.DateTimeField(default=timezone.now)
    released_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["offer_line", "state"], name="mkt_offeruse_line_state")]
        constraints = [
            models.CheckConstraint(condition=Q(qty__gte=1), name="mkt_offeruse_qty_ok"),
            models.CheckConstraint(
                condition=(
                    Q(state="reserved", released_at__isnull=True, consumed_at__isnull=True)
                    | Q(state="released", released_at__isnull=False, consumed_at__isnull=True)
                    | Q(state="consumed", consumed_at__isnull=False, released_at__isnull=True)
                ),
                name="mkt_offeruse_timestamps",
            ),
        ]

    def __str__(self) -> str:
        return f"use of offer line {self.offer_line_id} by order line {self.order_line_id}"
