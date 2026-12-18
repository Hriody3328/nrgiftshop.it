"""Shared builders of the plan-011 storefront coupon tests (real marketing rows, no mocks)."""

import re
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.marketing.models import Coupon

FINGERPRINT = re.compile(r'name="quote_fingerprint" id="id_quote_fingerprint" value="([^"]+)"')
D = Decimal


def make_coupon(code: str = "NATALE10", **kw: Any) -> Coupon:
    """A live coupon (10 % off, started yesterday, one use per customer). Override any column."""
    now = timezone.now()
    values: dict[str, Any] = {
        "name": f"Test {code}",
        "kind": "percent",
        "value": D("10"),
        "starts_at": now - timedelta(days=1),
        "updated_at": now,
    }
    values.update(kw)
    if values["kind"] == "free_shipping":
        values["value"] = D("0")
    return Coupon.objects.create(code=code, **values)


def expire(code: str) -> None:
    now = timezone.now()
    Coupon.objects.filter(code=code).update(
        starts_at=now - timedelta(days=3), ends_at=now - timedelta(days=1), updated_at=now
    )


def pause(code: str) -> None:
    Coupon.objects.filter(code=code).update(status="paused", updated_at=timezone.now())


def fingerprint_of(html: str) -> str:
    found = FINGERPRINT.search(html)
    assert found, "the page has no quote_fingerprint input"
    return found.group(1)
