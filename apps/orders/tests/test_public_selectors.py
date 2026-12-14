"""plan-003 P4: units sold counts only SOLD_STATUSES inside the window."""

from datetime import timedelta

import pytest
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.catalogue.models import Product
from apps.orders.public_selectors import SOLD_STATUSES, units_sold_subquery

from .factories import make_line, make_order

pytestmark = pytest.mark.django_db


def _sold(product: Product, **kw) -> int:
    row = Product.objects.annotate(sold=Coalesce(units_sold_subquery(**kw), Value(0))).get(
        pk=product.pk
    )
    return row.sold


def test_only_sold_statuses_in_window(variant):
    product = variant.product
    now = timezone.now()
    for status in ("confirmed", "shipped", "ready_for_pickup", "delivered", "partially_returned"):
        make_line(make_order(status=status, created_at=now), variant, qty=2)
    for status in ("new", "rejected", "expired", "cancelling", "cancelled", "returned"):
        make_line(make_order(status=status, created_at=now), variant, qty=7)
    assert len(SOLD_STATUSES) == 5
    assert _sold(product) == 10


def test_window_and_other_products(variant, variant2):
    now = timezone.now()
    make_line(make_order(status="confirmed", created_at=now - timedelta(days=89)), variant, qty=3)
    make_line(make_order(status="confirmed", created_at=now - timedelta(days=91)), variant, qty=5)
    make_line(make_order(status="confirmed", created_at=now), variant2, qty=4)
    assert _sold(variant.product) == 3
    assert _sold(variant.product, days=120) == 8
    assert _sold(variant2.product) == 4


def test_zero_when_nothing_sold_and_one_query(variant, django_assert_num_queries):
    with django_assert_num_queries(1):
        assert _sold(variant.product) == 0
