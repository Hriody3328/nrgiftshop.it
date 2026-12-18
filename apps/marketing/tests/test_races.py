"""CT07 / R9: the coupon use limits under real threads on PostgreSQL (K16)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.marketing.models import LIVE_STATES, CouponUse
from apps.marketing.services import coupons, uses
from apps.marketing.tests.test_placement import guest_fp
from apps.marketing.tests.test_services_coupons import base
from apps.orders.errors import CouponRefused, PriceChanged
from apps.orders.models import Order
from apps.orders.services.expiry import expire_due
from apps.orders.tests.svc import assert_stock_ok, place, stock_up
from apps.orders.tests.test_races import run_threads

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked2(owner, variant2, shop_ready):
    """A second stocked variant: each racing buyer takes their own, so the stock row lock cannot
    serialise them and only the Coupon row lock decides who gets the last use."""
    stock_up(owner, variant2, 20)
    return variant2


def buyer(variant, code, email, tag, fp):
    """A placement thunk for `run_threads` (own ip and session per buyer)."""
    return lambda: place(
        (variant, 1), coupon_code=code, email=email, ip=f"ip-{tag}", session=f"s-{tag}",
        fingerprint=fp,
    )  # fmt: skip


def outcome(results) -> tuple[list, list]:
    ok = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, Exception)]
    return ok, errors


def live_uses(coupon) -> int:
    return CouponUse.objects.filter(coupon=coupon, state__in=LIVE_STATES).count()


def test_ct07_the_last_total_use_goes_to_exactly_one_buyer(stocked, stocked2, make_coupon):
    c = make_coupon("LAST1", max_uses=1, max_uses_per_customer=None)
    results = run_threads(
        buyer(stocked, "LAST1", "a@x.test", "a", guest_fp(stocked, "LAST1")),
        buyer(stocked2, "LAST1", "b@x.test", "b", guest_fp(stocked2, "LAST1")),
    )  # fmt: skip
    ok, errors = outcome(results)
    assert len(ok) == 1 and len(errors) == 1
    assert isinstance(errors[0], CouponRefused) and errors[0].code == "used_up"
    assert Order.objects.count() == 1 and live_uses(c) == 1
    assert_stock_ok()


def test_ct07_the_same_email_cannot_use_a_per_customer_coupon_twice(stocked, stocked2, make_coupon):
    c = make_coupon("PERSON1")  # one per customer
    results = run_threads(
        buyer(stocked, "PERSON1", "same@x.test", "a", guest_fp(stocked, "PERSON1")),
        buyer(stocked2, "PERSON1", "same@x.test", "b", guest_fp(stocked2, "PERSON1")),
    )  # fmt: skip
    ok, errors = outcome(results)
    assert len(ok) == 1 and len(errors) == 1
    assert isinstance(errors[0], CouponRefused) and errors[0].code == "already_used"
    assert Order.objects.count() == 1 and live_uses(c) == 1


def test_ct07b_plus_aliases_share_one_email_key_and_still_use_once(stocked, stocked2, make_coupon):
    c = make_coupon("ALIASRACE")
    results = run_threads(
        buyer(stocked, "ALIASRACE", "a+1@x.test", "a", guest_fp(stocked, "ALIASRACE")),
        buyer(stocked2, "ALIASRACE", "a+2@x.test", "b", guest_fp(stocked2, "ALIASRACE")),
    )  # fmt: skip
    ok, errors = outcome(results)
    assert len(ok) == 1 and len(errors) == 1
    assert isinstance(errors[0], CouponRefused) and errors[0].code == "already_used"
    assert live_uses(c) == 1


def test_ct07c_placement_racing_pause_and_edit_never_hangs(owner, stocked, make_coupon):
    c = make_coupon("RACEEDIT", max_uses_per_customer=None)
    fp = guest_fp(stocked, "RACEEDIT")
    results = run_threads(
        buyer(stocked, "RACEEDIT", "a@x.test", "a", fp),
        lambda: coupons.pause(c.pk, actor=owner),
        lambda: coupons.update_coupon(
            c.pk, actor=owner, loaded_at=c.updated_at, data=base(code="raceedit", name="Renamed")
        ),
    )  # fmt: skip
    placed, others = results[0], results[1:]
    assert isinstance(placed, Exception) is False or isinstance(
        placed, (CouponRefused, PriceChanged)
    )
    assert all(
        not isinstance(r, Exception) or r.__class__.__name__ == "StaleCoupon" for r in others
    )
    n_orders = Order.objects.count()
    assert n_orders == live_uses(c) == (0 if isinstance(placed, Exception) else 1)
    assert_stock_ok()


def test_ct07d_reserve_racing_a_release_keeps_the_limit(stocked, make_coupon):
    c = make_coupon("RELRACE", max_uses=1, max_uses_per_customer=None)
    fp = guest_fp(stocked, "RELRACE")  # the page of a buyer who saw the coupon free
    first = place(
        (stocked, 1), coupon_code="RELRACE", email="a@x.test", ip="ip-a", session="s-a"
    ).order
    Order.objects.filter(pk=first.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    results = run_threads(
        buyer(stocked, "RELRACE", "b@x.test", "b", fp),
        lambda: expire_due(),
        lambda: uses.release(Order.objects.get(pk=first.pk)),
    )  # fmt: skip
    assert not isinstance(results[1], Exception) and not isinstance(results[2], Exception)
    first_use = CouponUse.objects.get(order_id=first.pk)
    assert first_use.state == "released"  # expiry and release both ended it, once
    if isinstance(results[0], Exception):  # the buyer reserved before the release: used_up
        assert isinstance(results[0], CouponRefused) and results[0].code == "used_up"
        assert live_uses(c) == 0
    else:  # the release came first: the buyer holds the one live use
        assert live_uses(c) == 1
        assert CouponUse.objects.get(order_id=results[0].order.pk).state in LIVE_STATES
