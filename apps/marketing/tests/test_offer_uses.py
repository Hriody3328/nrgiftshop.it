"""OT07, OT09, OT10: the offer through the real `place_order`, the lifecycle and the counter."""

import logging
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import transaction
from django.utils import timezone

from apps.marketing.models import OfferLine, OfferUse
from apps.marketing.services import offer_uses, offers
from apps.marketing.tests.offer_helpers import line, make_offer
from apps.orders.errors import OfferChanged
from apps.orders.fingerprint import make_fingerprint
from apps.orders.models import Order, OrderLine
from apps.orders.pin import pin_for
from apps.orders.pricing import quote
from apps.orders.selectors import build_context
from apps.orders.services import ledger, lifecycle
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.services.expiry import expire_due
from apps.orders.tests.svc import (
    assert_stock_ok,
    confirmed_c,
    fingerprint_for,
    items_of,
    make_customer,
    place,
    stock_up,
)
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def counters(offer_line: OfferLine) -> tuple[int, int]:
    offer_line.refresh_from_db()
    return offer_line.reserved_qty, offer_line.sold_qty


def only_line(offer) -> OfferLine:
    return offer.lines.get()


def quote_of(*pairs):
    items = items_of(*pairs)
    ctx = build_context(items, delivery_method="standard", cap="50100", payment_option="A")
    return quote(items, ctx)


# --- OT07: placement ---------------------------------------------------------------------------
def test_a_split_order_saves_both_parts_and_the_use_sits_on_the_offer_part(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5))
    o = place((stocked, 7)).order
    rows = list(OrderLine.objects.filter(order=o).order_by("position"))
    assert [(r.qty, r.unit_price, r.list_price) for r in rows] == [
        (5, D("20.00"), D("25.00")),
        (2, D("25.00"), D("25.00")),
    ]
    assert o.subtotal == D("150.00") and o.savings == D("25.00") and o.total == D("150.00")
    use = OfferUse.objects.get()
    assert (use.order_line_id, use.qty, use.state) == (rows[0].pk, 5, "reserved")
    assert counters(only_line(offer)) == (5, 0)
    assert not OfferUse.objects.filter(order_line=rows[1]).exists()
    assert_stock_ok()


def test_prices_and_uses_are_frozen_after_the_offer_changes(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5))
    o = place((stocked, 2)).order
    offers.end_now(offer.pk, actor=owner)
    o.refresh_from_db()
    assert o.total == D("45.90") and OrderLine.objects.get(order=o).unit_price == D("20.00")
    assert OfferUse.objects.get().state == "reserved"


def test_two_variants_each_use_goes_to_its_own_offer_part(owner, stocked, variant2):
    stock_up(owner, variant2, 20)
    offer = make_offer(owner, line(stocked, qty=1), line(variant2, qty=2, type="fixed", value="10"))
    o = place((stocked, 3), (variant2, 4)).order
    rows = list(OrderLine.objects.filter(order=o).order_by("position"))
    assert [(r.variant_id, r.qty, r.unit_price) for r in rows] == [
        (stocked.pk, 1, D("20.00")),
        (stocked.pk, 2, D("25.00")),
        (variant2.pk, 2, D("10.00")),
        (variant2.pk, 2, D("25.00")),
    ]
    uses = {u.order_line_id: u for u in OfferUse.objects.all()}
    assert set(uses) == {rows[0].pk, rows[2].pk}
    assert {u.offer_line.variant_id for u in uses.values()} == {stocked.pk, variant2.pk}
    assert offer.lines.count() == 2
    assert_stock_ok()


def test_an_order_without_an_offer_creates_no_use(stocked):
    place((stocked, 2))
    assert OfferUse.objects.count() == 0


def stale_fp(items_pairs):
    items = items_of(*items_pairs)
    return fingerprint_for(
        items, option="A", delivery="standard", cap="50100", user=None, email="buyer@example.test"
    )


def test_offer_ended_between_page_and_submit_is_offer_changed_ended(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5))
    fp = stale_fp([(stocked, 2)])
    offers.end_now(offer.pk, actor=owner)
    with pytest.raises(OfferChanged) as exc:
        place((stocked, 2), fingerprint=fp)
    assert exc.value.reason == "ended"
    assert Order.objects.count() == 0 and OfferUse.objects.count() == 0
    assert counters(only_line(offer)) == (0, 0)
    assert_stock_ok()


def test_offer_edited_between_page_and_submit_is_offer_changed_changed(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5))
    fp = stale_fp([(stocked, 2)])
    loaded = offer.updated_at
    offers.update_offer(
        offer.pk,
        actor=owner,
        loaded_at=loaded,
        data=offers.OfferInput(
            title_it="Natale", title_en="Christmas", ends_at=offer.ends_at,
            lines=(line(stocked, qty=5, value="30"),),
        ),
    )  # fmt: skip
    with pytest.raises(OfferChanged):
        place((stocked, 2), fingerprint=fp)
    assert Order.objects.count() == 0 and OfferUse.objects.count() == 0


def test_offer_sold_out_between_page_and_submit_is_offer_changed(owner, stocked):
    make_offer(owner, line(stocked, qty=1))
    fp = stale_fp([(stocked, 1)])
    place((stocked, 1), ip="ip-2", session="s2")  # somebody else takes the last offer unit
    with pytest.raises(OfferChanged):
        place((stocked, 1), fingerprint=fp)
    assert Order.objects.count() == 1


def reserve_attempt(order, q):
    with transaction.atomic():
        offer_uses.reserve(order, q)


def test_reserve_rechecks_everything_under_the_lock(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5), max_qty_per_order=3)
    q = quote_of((stocked, 3))  # the page's quote: 3 at the offer price
    o = place((stocked, 3)).order
    ol = only_line(offer)
    OfferUse.objects.all().delete()  # so a failed re-check is not hidden by an earlier use
    OfferLine.objects.filter(pk=ol.pk).update(reserved_qty=0)

    def refused(reason):
        with pytest.raises(OfferChanged) as exc:
            reserve_attempt(o, q)
        assert exc.value.reason == reason

    # stamp moved (an edit) -> changed
    OfferLine.objects.filter(pk=ol.pk).update(updated_at=timezone.now())
    refused("changed")
    OfferLine.objects.filter(pk=ol.pk).update(updated_at=ol.updated_at)
    # left too small -> changed
    OfferLine.objects.filter(pk=ol.pk).update(sold_qty=3)
    refused("changed")
    OfferLine.objects.filter(pk=ol.pk).update(sold_qty=0)
    # the per-order maximum was lowered -> changed
    offer.__class__.objects.filter(pk=offer.pk).update(max_qty_per_order=2)
    refused("changed")
    offer.__class__.objects.filter(pk=offer.pk).update(max_qty_per_order=3)
    # window closed at the lock clock -> ended
    OfferLine.objects.filter(pk=ol.pk).update(ends_at=timezone.now() - timedelta(seconds=1))
    refused("ended")
    OfferLine.objects.filter(pk=ol.pk).update(ends_at=ol.ends_at)
    # line vanished -> ended
    OfferLine.objects.filter(pk=ol.pk).delete()
    refused("ended")


def test_a_mismatched_order_and_quote_is_a_bug_and_raises(owner, stocked):
    make_offer(owner, line(stocked, qty=5))
    q = quote_of((stocked, 2))
    o = place((stocked, 3)).order  # a different qty than the quote
    OfferUse.objects.all().delete()
    with pytest.raises(RuntimeError):
        reserve_attempt(o, q)


# --- OT09: release / consume --------------------------------------------------------------------
def test_expire_releases_and_the_qty_is_free_again(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=3))
    o = place((stocked, 3)).order
    assert counters(only_line(offer)) == (3, 0)
    Order.objects.filter(pk=o.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    assert "expired 1" in expire_due()
    use = OfferUse.objects.get()
    assert use.state == "released" and use.released_at is not None and use.consumed_at is None
    assert counters(only_line(offer)) == (0, 0)
    again = place((stocked, 3), ip="i2", session="s2").order  # the freed offer qty is available
    assert again.total == D("60.00")
    assert_stock_ok()


def test_release_twice_changes_nothing_and_a_released_use_is_never_consumed(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=3))
    o = place((stocked, 2)).order
    assert offer_uses.release(o) == 1 and offer_uses.release(o) == 0
    assert offer_uses.consume(o) == 0
    assert counters(only_line(offer)) == (0, 0)


def test_reject_and_cancel_release(owner, staff, stocked):
    offer = make_offer(owner, line(stocked, qty=6))
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    lifecycle.reject(o, actor=staff, reason="cannot supply")
    assert OfferUse.objects.get(order_line__order=o).state == "released"
    o2 = place((stocked, 2), ip="i2", session="s2").order
    lifecycle.start_cancel(o2, actor=owner, reason="customer asked")
    assert OfferUse.objects.get(order_line__order=o2).state == "released"
    assert counters(only_line(offer)) == (0, 0)
    assert_stock_ok()


def paid_ready(order, staff):
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    return lifecycle.ready(order, actor=staff)


def test_refused_delivery_releases(owner, staff, stocked):
    offer = make_offer(owner, line(stocked, qty=6))
    o = confirmed_c(owner, staff, stocked, qty=2)
    ledger.record_staff_payment(o, method="cash", amount=D("20.00"), actor=staff)
    lifecycle.ready(o, actor=staff)
    lifecycle.refuse_delivery(o, actor=staff, reason="not at home")
    assert OfferUse.objects.get().state == "released"
    assert counters(only_line(offer)) == (0, 0)


def test_deliver_consumes_even_after_the_offer_ended_and_a_return_gives_nothing_back(
    owner, staff, stocked
):
    offer = make_offer(owner, line(stocked, qty=6))
    o = confirmed_c(owner, staff, stocked, qty=2)
    assert counters(only_line(offer)) == (2, 0)
    offers.end_now(offer.pk, actor=owner)
    paid_ready(o, staff)
    o.refresh_from_db()
    lifecycle.deliver(o, actor=staff, pin=pin_for(o.pk, o.pin_version))
    use = OfferUse.objects.get()
    assert use.state == "consumed" and use.consumed_at is not None
    assert counters(only_line(offer)) == (0, 2)
    assert offer_uses.consume(o) == 0  # twice: no-op
    assert offer_uses.release(o) == 0  # OF19: a consumed use is never released
    assert counters(only_line(offer)) == (0, 2)
    assert_stock_ok()


def test_a_missing_reservation_is_logged_and_never_blocks_the_delivery(
    owner, staff, stocked, caplog
):
    make_offer(owner, line(stocked, qty=6))
    o = confirmed_c(owner, staff, stocked, qty=2)
    offer_uses.release(o)  # the use exists but is no longer reserved
    paid_ready(o, staff)
    o.refresh_from_db()
    with caplog.at_level(logging.WARNING, logger="apps.marketing.services.offer_uses"):
        lifecycle.deliver(o, actor=staff, pin=pin_for(o.pk, o.pin_version))
    o.refresh_from_db()
    assert o.status == "delivered"
    assert any("marketing.offer_use_missing" in r.message for r in caplog.records)


def test_orders_without_offer_rows_cost_one_query_each_and_log_nothing(
    stocked, django_assert_num_queries, caplog
):
    o = place((stocked, 1)).order
    with django_assert_num_queries(2), caplog.at_level(logging.WARNING):
        assert offer_uses.release(o) == 0 and offer_uses.consume(o) == 0
    assert not caplog.records


# --- OT10: the counter --------------------------------------------------------------------------
def test_counter_sale_applies_the_offer_and_consumes_at_once(owner, staff, stocked):
    offer = make_offer(owner, line(stocked, qty=2))
    preview = quote_of((stocked, 3))
    o = create_counter_sale(
        list(items_of((stocked, 3))), CounterPayment("cash"), actor=staff, customer=None
    )
    assert o.total == D("65.00") == preview.subtotal  # 2 x 20.00 + 1 x 25.00, no shipping
    use = OfferUse.objects.get()
    assert use.state == "consumed" and use.qty == 2
    assert counters(only_line(offer)) == (0, 2)
    assert VariantStock.objects.get(variant=stocked).on_hand == 17
    assert [r.qty for r in OrderLine.objects.filter(order=o).order_by("position")] == [2, 1]
    assert make_fingerprint(preview)  # the preview is a normal quote
    assert_stock_ok()


def test_a_coupon_through_the_real_placement_discounts_only_the_normal_part(
    owner, stocked, make_coupon
):
    make_coupon("NATALE10")
    make_offer(owner, line(stocked, qty=5))
    o = place((stocked, 7), coupon_code="NATALE10").order
    rows = list(OrderLine.objects.filter(order=o).order_by("position"))
    assert [(r.qty, r.unit_price, r.coupon_share) for r in rows] == [
        (5, D("20.00"), D("0.00")),
        (2, D("25.00"), D("5.00")),
    ]
    assert (o.coupon_code, o.coupon_discount, o.total) == ("NATALE10", D("5.00"), D("145.00"))
    assert OfferUse.objects.get().order_line_id == rows[0].pk
    assert_stock_ok()
