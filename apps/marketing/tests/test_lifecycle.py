"""CT08 (release / consume), CT09 (counter), CT10 (DB guards), R13."""

import logging
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from apps.marketing.models import Coupon, CouponUse
from apps.marketing.services import coupons, uses
from apps.orders.errors import CouponRefused
from apps.orders.models import Order
from apps.orders.pin import pin_for
from apps.orders.services import ledger, lifecycle
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.services.expiry import expire_due
from apps.orders.tests.svc import (
    assert_stock_ok,
    confirmed_c,
    items_of,
    make_customer,
    place,
)
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def state_of(order) -> str:
    return CouponUse.objects.get(order=order).state


def test_expire_releases_the_use_and_the_code_is_usable_again(stocked, make_coupon):
    make_coupon("ONLY1", max_uses=1, max_uses_per_customer=None)
    a = place((stocked, 2), option="A", coupon_code="ONLY1").order
    assert state_of(a) == "reserved"
    Order.objects.filter(pk=a.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    assert "expired 1" in expire_due()
    use = CouponUse.objects.get(order=a)
    assert use.state == "released" and use.released_at is not None and use.consumed_at is None
    again = place((stocked, 2), option="A", coupon_code="ONLY1", ip="i2", session="s2").order
    assert again.coupon_code == "ONLY1"  # the freed use is available
    assert_stock_ok()


def test_release_is_idempotent(stocked, make_coupon):
    make_coupon("TWICE")
    o = place((stocked, 1), coupon_code="TWICE").order
    assert uses.release(o) == 1 and uses.release(o) == 0
    assert state_of(o) == "released"
    assert uses.consume(o) == 0  # a released use is never consumed


def test_reject_releases_the_use(stocked, make_coupon, staff):
    make_coupon("REJ")
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer, coupon_code="REJ").order
    assert o.coupon_code == "REJ" and o.total == D("45.00")
    lifecycle.reject(o, actor=staff, reason="cannot supply")
    assert state_of(o) == "released"


def test_cancel_releases_the_use(stocked, make_coupon, owner):
    make_coupon("CAN")
    o = place((stocked, 1), option="A", coupon_code="CAN").order
    assert state_of(o) == "reserved"
    lifecycle.start_cancel(o, actor=owner, reason="customer asked")  # nothing paid: ends at once
    o.refresh_from_db()
    assert o.status == "cancelled" and state_of(o) == "released"


def paid_ready(order, staff):
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    return lifecycle.ready(order, actor=staff)


def test_deliver_consumes_even_after_the_coupon_ended_or_was_paused(
    owner, staff, stocked, make_coupon
):
    c = make_coupon("DELIV")
    o = confirmed_c(owner, staff, stocked, coupon_code="DELIV")
    assert o.coupon_code == "DELIV" and state_of(o) == "reserved"
    coupons.pause(c.pk, actor=owner)
    coupons.end_now(c.pk, actor=owner)
    paid_ready(o, staff)
    o.refresh_from_db()
    lifecycle.deliver(o, actor=staff, pin=pin_for(o.pk, o.pin_version))
    use = CouponUse.objects.get(order=o)
    assert use.state == "consumed" and use.consumed_at is not None
    assert uses.consume(o) == 0  # twice: no-op
    assert CouponUse.objects.filter(order=o, state="consumed").count() == 1


def test_a_missing_reservation_is_logged_and_never_blocks_the_delivery(
    owner, staff, stocked, make_coupon, caplog
):
    make_coupon("GONE")
    o = confirmed_c(owner, staff, stocked, coupon_code="GONE")
    CouponUse.objects.filter(order=o).delete()
    paid_ready(o, staff)
    o.refresh_from_db()
    with caplog.at_level(logging.WARNING, logger="apps.marketing.services.uses"):
        lifecycle.deliver(o, actor=staff, pin=pin_for(o.pk, o.pin_version))
    o.refresh_from_db()
    assert o.status == "delivered"
    assert any("marketing.coupon_use_missing" in r.message for r in caplog.records)


def test_orders_without_a_coupon_cost_no_coupon_queries(stocked, django_assert_num_queries):
    o = place((stocked, 1)).order
    with django_assert_num_queries(0):
        assert uses.release(o) == 0 and uses.consume(o) == 0


# --- CT09: the counter ---------------------------------------------------------------------------
def sale(variant, actor, *, code="", customer=None, qty=2):
    return create_counter_sale(
        list(items_of((variant, qty))),
        CounterPayment("cash"),
        actor=actor,
        customer=customer,
        coupon_code=code,
    )


def test_counter_reserves_and_consumes_in_one_transaction(staff, stocked, make_coupon):
    c = make_coupon("SHOP5", kind="amount", value=D("5.00"), max_uses_per_customer=None)
    o = sale(stocked, staff, code="shop5")
    assert (o.coupon_code, o.coupon_discount, o.total) == ("SHOP5", D("5.00"), D("45.00"))
    use = CouponUse.objects.get(order=o)
    assert use.coupon_id == c.pk and use.state == "consumed" and use.email_hash == ""
    assert VariantStock.objects.get(variant=stocked).on_hand == 18


def test_counter_refuses_a_personal_coupon_without_a_customer_and_writes_nothing(
    staff, stocked, make_coupon
):
    make_coupon("PERS", personal=True, recipients=("anna@x.test",))
    with pytest.raises(CouponRefused) as exc:
        sale(stocked, staff, code="PERS")
    assert exc.value.code == "invalid"
    assert Order.objects.count() == 0 and CouponUse.objects.count() == 0
    assert VariantStock.objects.get(variant=stocked).on_hand == 20


def test_counter_free_shipping_is_refused_nothing_to_waive(staff, stocked, make_coupon):
    make_coupon("SHIPFREE", kind="free_shipping", value=D("0"))
    with pytest.raises(CouponRefused) as exc:
        sale(stocked, staff, code="SHIPFREE")
    assert exc.value.code == "nothing_to_waive"


def test_counter_unknown_or_unapplied_code_is_refused(staff, stocked):
    with pytest.raises(CouponRefused) as exc:
        sale(stocked, staff, code="NOSUCH")
    assert exc.value.code == "invalid"


def test_counter_personal_and_per_customer_with_a_linked_customer(owner, stocked, make_coupon):
    user = make_customer()
    make_coupon("MINE", personal=True, recipients=(user.email,))
    o = sale(stocked, owner, code="MINE", customer=user)
    assert o.coupon_code == "MINE" and CouponUse.objects.get(order=o).user_id == user.pk
    with pytest.raises(CouponRefused) as exc:  # one per customer
        sale(stocked, owner, code="MINE", customer=user)
    assert exc.value.code in ("already_used", "used_up")
    assert CouponUse.objects.count() == 1


def test_counter_per_customer_limit_follows_the_account_across_channels(
    owner, staff, stocked, make_coupon
):
    make_coupon("PERCUST")  # 10%, one per customer
    user = make_customer()
    place((stocked, 1), user=user, coupon_code="PERCUST", email=user.email)
    with pytest.raises(CouponRefused) as exc:
        sale(stocked, owner, code="PERCUST", customer=user)
    assert exc.value.code == "already_used"


# --- CT10: DB guards -----------------------------------------------------------------------------
def test_ct10_order_coupon_code_is_frozen_after_placement(stocked, make_coupon):
    make_coupon("FROZEN")
    o = place((stocked, 1), coupon_code="FROZEN").order
    with pytest.raises(DatabaseError), transaction.atomic():
        Order.objects.filter(pk=o.pk).update(coupon_code="OTHER")


def test_ct10_one_use_per_order_and_state_timestamps(stocked, make_coupon):
    c = make_coupon("DBG")
    other = make_coupon("DBG2")
    o = place((stocked, 1), coupon_code="DBG").order
    with pytest.raises(IntegrityError), transaction.atomic():
        CouponUse.objects.create(coupon=other, order=o, discount=D("1.00"))
    use = CouponUse.objects.get(order=o)
    with pytest.raises(IntegrityError), transaction.atomic():
        CouponUse.objects.filter(pk=use.pk).update(state="consumed")  # no consumed_at
    with pytest.raises(IntegrityError), transaction.atomic():
        CouponUse.objects.filter(pk=use.pk).update(state="bogus")
    with pytest.raises(IntegrityError), transaction.atomic():
        CouponUse.objects.filter(pk=use.pk).update(discount=D("-1"))
    assert c.pk == use.coupon_id


def test_ct10_a_used_coupon_and_an_order_with_a_use_cannot_be_deleted(stocked, make_coupon):
    c = make_coupon("PROT")
    o = place((stocked, 1), coupon_code="PROT").order
    with pytest.raises(ProtectedError):
        c.delete()
    with pytest.raises(ProtectedError):
        Order.objects.get(pk=o.pk).delete()


def test_coupon_table_constraints(db):
    base = {"name": "x", "kind": "percent", "value": D("10"), "starts_at": timezone.now()}
    bad = [
        {"code": "lower1"},
        {"code": "-BAD"},
        {"code": "AB"},
        {"code": "OKA1", "value": D("0")},
        {"code": "OKA2", "value": D("101")},
        {"code": "OKA3", "kind": "amount", "max_discount": D("5")},
        {"code": "OKA4", "kind": "free_shipping", "value": D("1")},
        {"code": "OKA5", "ends_at": timezone.now() - timedelta(days=1)},
        {"code": "OKA6", "max_uses": 0},
        {"code": "OKA7", "min_subtotal": D("-1")},
    ]
    for over in bad:
        with pytest.raises(IntegrityError), transaction.atomic():
            Coupon.objects.create(**{**base, **over})
    Coupon.objects.create(**{**base, "code": "FINE-1"})
    with pytest.raises(IntegrityError), transaction.atomic():
        Coupon.objects.create(**{**base, "code": "FINE-1"})
