# ruff: noqa: F401, F811  (fixtures imported from the orders and checkout tests)
"""plan-011 fix round 1 on the storefront: the Apply form skips browser validation (5) and a
badly formatted code clears the stored one, never keeps pricing the old one (6)."""

import re

import pytest

from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.storefront.tests.coupon_helpers import make_coupon
from apps.storefront.tests.test_checkout_views import _env, cart_for, stocked, u
from apps.storefront.tests.test_coupon_views import DISCOUNT, HTMX, apply, cart, stored

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
POSTED = {"delivery_method": "standard", "cap": "50100", "payment_option": "A"}


def test_the_coupon_form_has_novalidate(client, cart):
    html = client.get(u("checkout")).text
    tag = re.search(r'<form id="co-coupon"[^>]*>', html)
    assert tag and "novalidate" in tag.group(0)


@pytest.mark.parametrize("htmx", [True, False])
def test_a_bad_format_in_the_cart_clears_the_old_code(client, cart, htmx):
    make_coupon("NATALE10")
    apply(client, "natale10")
    assert stored(client) == "NATALE10"
    r = apply(client, "x!", htmx=htmx)
    assert r.status_code == (200 if htmx else 422)
    assert stored(client) is None
    assert DISCOUNT not in client.get(u("cart")).text


@pytest.mark.parametrize("htmx", [True, False])
def test_a_bad_format_at_checkout_clears_the_old_code(client, cart, htmx):
    make_coupon("NATALE10")
    client.post(u("checkout_coupon"), {"code": "natale10", **POSTED}, **HTMX)
    assert stored(client) == "NATALE10"
    r = client.post(u("checkout_coupon"), {"code": "x!", **POSTED}, **(HTMX if htmx else {}))
    assert r.status_code == (200 if htmx else 422)
    assert stored(client) is None
    assert DISCOUNT not in r.text
