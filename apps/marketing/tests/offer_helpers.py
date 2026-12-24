"""Builders for the offer tests: a real offer through `create_offer`, a pure fact for rule tests."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.marketing.offer_models import Offer, OfferLine
from apps.marketing.offer_rules import OfferFact
from apps.marketing.services.offers import LineInput, OfferInput, create_offer
from apps.orders.tests.pricing_helpers import NOW

D = Decimal


def line(variant: Any, qty: int = 5, type: str = "pct", value: str = "20") -> LineInput:
    return LineInput(variant.pk, type, D(value), qty)


def make_offer(owner: Any, *lines: LineInput, **over: Any) -> Offer:
    """An offer that started an hour ago and ends in two days (so it is Active now)."""
    now = timezone.now()
    values: dict[str, Any] = {
        "title_it": "Natale",
        "title_en": "Christmas",
        "starts_at": now - timedelta(hours=1),
        "ends_at": now + timedelta(days=2),
    }
    values.update(over)
    # the service clamps a past start to "now": move the rows back so the offer really started
    started = values["starts_at"]
    offer = create_offer(actor=owner, data=OfferInput(lines=tuple(lines), **values))
    if started < offer.starts_at:
        Offer.objects.filter(pk=offer.pk).update(starts_at=started)
        OfferLine.objects.filter(offer=offer).update(starts_at=started)
        offer.refresh_from_db()
    return offer


def fact(**over: Any) -> OfferFact:
    values: dict[str, Any] = {
        "variant_id": 1,
        "offer_line_id": 11,
        "offer_id": 5,
        "discount_type": "pct",
        "value": D("20"),
        "left": 5,
        "max_per_order": None,
        "stamp": "stamp-1",
        "starts_at": NOW - timedelta(hours=1),
        "ends_at": NOW + timedelta(days=1),
    }
    values.update(over)
    return OfferFact(**values)


def at(offset_hours: float = 0) -> datetime:
    return NOW + timedelta(hours=offset_hours)
