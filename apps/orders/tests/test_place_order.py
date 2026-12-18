"""place_order: frozen prices, snapshots, token, fingerprint, option gating, limits, strikes,
idempotency (T24, T10 part, T23, O5, V18, V25)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.orders import tokens
from apps.orders.errors import (
    CheckoutKeyUsed,
    CouponRefused,
    LimitReached,
    OptionNotAllowed,
    PriceChanged,
    QuoteRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderEvent, OrderLine
from apps.orders.pricing import QuoteItem
from apps.orders.pricing_providers import (
    isolated_registry,
    register_facts_loader,
    register_provider,
)
from apps.orders.tests.pricing_helpers import FakeCoupon
from apps.orders.tests.svc import (
    assert_stock_ok,
    items_of,
    make_customer,
    place,
    stock_up,
)
from apps.stock.errors import ShortStockError
from apps.stock.models import StockReservation, VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 10)
    return variant


def test_place_freezes_prices_snapshots_token_and_reserves(stocked):
    placed = place((stocked, 2), option="A")
    o = placed.order
    assert o.status == "new" and o.number.startswith("NR-")
    assert (o.subtotal, o.shipping_fee, o.total) == (D("50.00"), D("5.90"), D("55.90"))
    assert o.deposit_amount == 0 and o.expires_at is not None
    delta = o.expires_at - timezone.now()
    assert timedelta(minutes=29) < delta <= timedelta(minutes=30)
    line = OrderLine.objects.get(order=o)
    assert (line.qty, line.unit_price, line.sku) == (2, D("25.00"), stocked.sku)
    assert line.product_name_it == "Rosa"
    # the raw token is shown once; only its hash is stored
    assert placed.raw_token and placed.raw_token not in (o.access_token_hash,)
    assert o.access_token_hash == tokens.hash_token(placed.raw_token)
    assert tokens.verify_token(o.access_token_hash, o.token_expires_at, placed.raw_token)
    assert StockReservation.objects.get(order_line=line).qty == 2
    assert VariantStock.objects.get(variant=stocked).reserved == 2
    ev = OrderEvent.objects.get(order=o, type="placed")
    assert "email" not in str(ev.data) and "buyer" not in str(ev.data)
    assert_stock_ok()


def test_c_order_gets_the_long_window_and_b_gets_a_frozen_deposit(stocked):
    buyer = make_customer(verified=True)
    c = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    assert timedelta(hours=47) < c.expires_at - timezone.now() <= timedelta(hours=48)
    b = place(
        (stocked, 2), option="B", delivery="pickup", user=buyer, ip="ip-2", session="s2"
    ).order
    assert b.deposit_amount == D("15.00")  # 30 % of 50.00 (no shipping for pickup)
    assert timedelta(minutes=29) < b.expires_at - timezone.now() <= timedelta(minutes=30)


def test_t24_fingerprint_mismatch_is_price_changed_and_nothing_is_created(stocked):
    stale = place((stocked, 1)).order  # a valid first order only to grab a fingerprint source
    del stale
    from apps.orders.tests.svc import fingerprint_for

    items = items_of((stocked, 2))
    fp = fingerprint_for(items, option="A", delivery="standard", cap="50100", user=None)
    stocked.price = D("30.00")
    stocked.save(update_fields=["price"])
    before = (Order.objects.count(), StockReservation.objects.count())
    with pytest.raises(PriceChanged):
        place(items=items, fingerprint=fp, session="s-other", ip="ip-other")
    assert (Order.objects.count(), StockReservation.objects.count()) == before
    assert VariantStock.objects.get(variant=stocked).reserved == 1


@pytest.mark.parametrize("garbage", ["", "garbage", "a.b.c"])
def test_a_missing_or_invalid_fingerprint_is_refused(stocked, garbage):
    with pytest.raises(PriceChanged):
        place((stocked, 1), fingerprint=garbage or "x")
    assert Order.objects.count() == 0


def test_forged_option_is_refused_and_nothing_is_created(stocked):
    # a guest asks for C with a fingerprint made for C: the fingerprint matches, the gate refuses
    with pytest.raises(OptionNotAllowed) as exc:
        place((stocked, 2), option="C", delivery="pickup")
    assert exc.value.reason == "needs_verified"
    with pytest.raises(OptionNotAllowed):
        place((stocked, 2), option="B", delivery="standard", user=make_customer())
    assert Order.objects.count() == 0 and StockReservation.objects.count() == 0


def test_unknown_option_and_unbuyable_items_are_refused(stocked):
    with pytest.raises(OptionNotAllowed):
        place((stocked, 1), option="Z")
    stocked.active = False
    stocked.save(update_fields=["active"])
    with pytest.raises(QuoteRefused):
        place((stocked, 1))
    assert Order.objects.count() == 0


def test_short_stock_is_a_stock_error_and_creates_nothing(stocked):
    place((stocked, 8))
    with pytest.raises(ShortStockError):
        place((stocked, 5), session="s2", ip="ip-2")
    assert Order.objects.count() == 1  # the first one only
    assert_stock_ok()


def test_t09b_line_cap_and_duplicate_lines_are_clean_refusals(stocked):
    with pytest.raises(QuoteRefused) as exc:
        place((stocked, 11))
    assert "line_qty_cap" in exc.value.codes
    with pytest.raises(QuoteRefused) as dup:
        place(items=(QuoteItem(stocked.pk, 3), QuoteItem(stocked.pk, 3)))
    assert "duplicate_item" in dup.value.codes
    assert Order.objects.count() == 0


def test_open_unpaid_limit_per_ip_session_and_user(stocked):
    for i in range(3):
        place((stocked, 1), ip="ip-A", session=f"s-{i}")
    with pytest.raises(LimitReached):
        place((stocked, 1), ip="ip-A", session="s-new")
    # another ip is fine, until its session fills up
    for i in range(3):
        place((stocked, 1), ip=f"ip-{i}", session="same-session")
    with pytest.raises(LimitReached):
        place((stocked, 1), ip="ip-9", session="same-session")
    buyer = make_customer()
    for i in range(3):
        place((stocked, 1), ip=f"ip-u{i}", session=f"s-u{i}", user=buyer, option="A")
    with pytest.raises(LimitReached):
        place((stocked, 1), ip="ip-u9", session="s-u9", user=buyer)
    assert_stock_ok()


def test_email_alone_does_not_block_a_victim(stocked):
    for i in range(3):
        place((stocked, 1), ip=f"ip-{i}", session=f"s-{i}", email="victim@example.test")
    place((stocked, 1), ip="ip-clean", session="s-clean", email="victim@example.test")


def expire_orders(stocked, n: int, *, tag: str, user=None, **place_kw) -> None:
    """Place `n` orders (each from its own ip / session unless `place_kw` pins them) and expire
    them at once, the way the job would."""
    for i in range(n):
        kw = {"ip": f"{tag}-ip-{i}", "session": f"{tag}-s-{i}", **place_kw}
        o = place((stocked, 1), user=user, **kw).order
        Order.objects.filter(pk=o.pk).update(
            status="expired", expired_at=timezone.now(), expires_at=None
        )


def test_strikes_three_expired_orders_in_24h_block_the_same_ip_key(stocked):
    expire_orders(stocked, 2, tag="a", ip="bad-ip")
    place((stocked, 1), ip="bad-ip", session="x1", email="n1@x.test")  # only 2 strikes
    expire_orders(stocked, 1, tag="b", ip="bad-ip")
    with pytest.raises(LimitReached):
        place((stocked, 1), ip="bad-ip", session="x2", email="n2@x.test")
    place((stocked, 1), ip="other-ip", session="x3", email="n3@x.test")


def test_strikes_older_than_24h_do_not_count(stocked):
    expire_orders(stocked, 3, tag="old", ip="old-ip")
    Order.objects.filter(placed_ip_key="old-ip").update(
        expired_at=timezone.now() - timedelta(hours=25)
    )
    place((stocked, 1), ip="old-ip", session="fresh", email="n1@x.test")


def test_strikes_on_an_email_count_only_with_the_same_ip_or_session(stocked):
    expire_orders(stocked, 3, tag="mail", ip="spam-ip", email="spam@example.test")
    with pytest.raises(LimitReached):  # same email AND same ip
        place((stocked, 1), ip="spam-ip", session="z1", email="spam@example.test")
    with pytest.raises(LimitReached):  # same email and an IP key that changed, same session
        expire_orders(stocked, 3, tag="mail2", session="spam-session", email="s2@example.test")
        place((stocked, 1), ip="new-ip", session="spam-session", email="s2@example.test")
    place((stocked, 1), ip="elsewhere", session="z3", email="spam@example.test")  # the victim


def test_an_attacker_cannot_lock_out_a_logged_in_victim_through_their_email(stocked):
    victim = make_customer()
    expire_orders(stocked, 3, tag="att", ip="attacker-ip", email=victim.email)
    placed = place(
        (stocked, 1), ip="victim-ip", session="victim-s", email=victim.email, user=victim
    )
    assert placed.order.placed_while_logged_in
    # and a guest from a third place using the victim's email is not blocked either
    place((stocked, 1), ip="third-ip", session="third-s", email=victim.email)


def test_a_logged_in_customer_is_struck_only_by_their_own_expired_orders(stocked):
    buyer = make_customer()
    expire_orders(stocked, 3, tag="mine", user=buyer)
    with pytest.raises(LimitReached):
        place((stocked, 1), ip="fresh-ip", session="fresh-s", user=buyer)
    other = make_customer()
    place((stocked, 1), ip="fresh-ip", session="fresh-s", user=other)


def test_q3_a_customer_has_one_open_c_order_within_the_pay_later_limit(stocked):
    buyer = make_customer(verified=True)
    first = place((stocked, 2), option="C", delivery="pickup", user=buyer, ip="i1", session="s1")
    with pytest.raises(LimitReached):
        place((stocked, 2), option="C", delivery="pickup", user=buyer, ip="i2", session="s2")
    with pytest.raises(LimitReached):
        place((stocked, 2), option="C", delivery="pickup", user=buyer, ip="i3", session="s3")
    # another payment option is not limited by Q3, nor is another customer
    place((stocked, 2), option="A", delivery="pickup", user=buyer, ip="i4", session="s4")
    other = make_customer(verified=True)
    place((stocked, 2), option="C", delivery="pickup", user=other, ip="i5", session="s5")
    # a finished order no longer counts
    Order.objects.filter(pk=first.order.pk).update(status="delivered")
    place((stocked, 2), option="C", delivery="pickup", user=buyer, ip="i6", session="s6")


def test_a_guest_order_linked_later_does_not_count_for_the_account(stocked):
    victim = make_customer()
    for i in range(3):  # three guest orders, then plan-007 links them to the account
        o = place((stocked, 1), ip=f"g-ip-{i}", session=f"g-s-{i}").order
        Order.objects.filter(pk=o.pk).update(user=victim)
    placed = place((stocked, 1), ip="v-ip", session="v-s", user=victim)
    assert placed.order.placed_while_logged_in


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "n" * 151),
        ("phone", "1" * 31),
        ("terms_version", "v" * 21),
        ("privacy_version", "v" * 21),
        ("email", "a" * 250 + "@x.test"),
        ("street", "s" * 151),
        ("city", "c" * 81),
        ("recipient", "r" * 151),
        ("address_phone", "1" * 31),
    ],
)
def test_too_long_input_is_a_validation_error_not_a_database_error(stocked, field, value):
    from apps.orders.services.placement import Address, Contact, place_order
    from apps.orders.tests.svc import fingerprint_for, items_of

    items = items_of((stocked, 1))
    fp = fingerprint_for(items, option="A", delivery="standard", cap="50100", user=None)
    address = Address(
        recipient=value if field == "recipient" else "Maria",
        street=value if field == "street" else "Via Roma 1",
        cap="50100",
        city=value if field == "city" else "Firenze",
        province="FI",
        phone=value if field == "address_phone" else "",
    )
    contact = Contact(
        email=value if field == "email" else "b@x.test",
        name=value if field == "name" else "Buyer",
        phone=value if field == "phone" else "",
    )
    from apps.orders.services.placement import PlaceOrderInput

    inp = PlaceOrderInput(
        items=items,
        contact=contact,
        address=address,
        delivery_method="standard",
        payment_option="A",
        language="it",
        checkout_key="k-long",
        quote_fingerprint=fp,
        terms_version=value if field == "terms_version" else "1",
        privacy_version=value if field == "privacy_version" else "1",
        placed_ip_key="ip",
        placed_session_hash="s",
    )
    with pytest.raises(ValidationFailed):
        place_order(inp)
    assert Order.objects.count() == 0


def test_same_checkout_key_replays_for_its_owner_and_is_refused_for_others(stocked):
    first = place((stocked, 1), key="key-1", session="s1")
    again = place((stocked, 1), key="key-1", session="s1")
    assert again.replayed and again.raw_token is None and again.order.pk == first.order.pk
    assert Order.objects.count() == 1 and VariantStock.objects.get(variant=stocked).reserved == 1
    with pytest.raises(CheckoutKeyUsed):
        place((stocked, 1), key="key-1", session="other-session")
    buyer = make_customer()
    with pytest.raises(CheckoutKeyUsed):
        place((stocked, 1), key="key-1", session="s1", user=buyer)
    user_order = place((stocked, 1), key="key-2", session="s9", user=buyer, ip="ip-9")
    assert place((stocked, 1), key="key-2", session="zzz", user=buyer, ip="ip-9").replayed
    assert user_order.order.user_id == buyer.pk


def test_pickup_order_has_no_address_and_no_shipping(stocked):
    o = place((stocked, 1), delivery="pickup").order
    assert o.addr_street == "" and o.shipping_fee == 0 and o.total == D("25.00")


# --- coupon seams (plan-011 C1) ------------------------------------------------------------
@pytest.fixture
def fake_coupon():
    with isolated_registry():
        provider = FakeCoupon()
        register_provider("coupon", provider)
        register_facts_loader("coupon", provider.loader)
        yield provider


def test_without_a_coupon_provider_a_code_changes_nothing(stocked):
    o = place((stocked, 2), coupon_code="TEN").order
    assert (o.coupon_code, o.coupon_discount, o.total) == ("", D("0.00"), D("55.90"))


def test_place_stores_the_coupon_code_discount_and_shares(stocked, fake_coupon):
    o = place((stocked, 2), coupon_code="ten").order
    assert o.coupon_code == "TEN" and o.coupon_discount == D("5.00")
    assert o.total == D("50.90")
    assert sum(OrderLine.objects.filter(order=o).values_list("coupon_share", flat=True)) == D(
        "5.00"
    )
    assert fake_coupon.calls == [("reserve", (o.pk, "TEN"))]


def test_a_code_that_did_not_apply_is_ignored_when_the_fingerprint_matches(stocked, fake_coupon):
    o = place((stocked, 1), coupon_code="NOPE").order  # fingerprint was made with the same state
    assert (o.coupon_code, o.coupon_discount) == ("", D("0.00"))


def test_coupon_refused_when_the_coupon_state_changed_and_there_is_an_error(stocked, fake_coupon):
    fp = place_fingerprint(stocked, "TEN")  # the page showed the discount
    with pytest.raises(CouponRefused) as exc:
        place((stocked, 1), coupon_code="EXPIRED", fingerprint=fp)
    assert exc.value.code == "expired"
    assert Order.objects.count() == 0 and fake_coupon.calls == []


def test_a_price_change_without_a_coupon_error_stays_price_changed(stocked, fake_coupon):
    fp = place_fingerprint(stocked, "")
    with pytest.raises(PriceChanged):
        place((stocked, 1), coupon_code="TEN", fingerprint=fp)  # applies now, page had none


def test_a_reserve_refusal_rolls_the_whole_placement_back(stocked, fake_coupon):
    fake_coupon.fail_reserve = "used_up"
    with pytest.raises(CouponRefused) as exc:
        place((stocked, 1), coupon_code="TEN")
    assert exc.value.code == "used_up"
    assert Order.objects.count() == 0 and StockReservation.objects.count() == 0
    assert_stock_ok()


def place_fingerprint(variant, code):
    from apps.orders.tests.svc import fingerprint_for

    return fingerprint_for(
        items_of((variant, 1)),
        option="A",
        delivery="standard",
        cap="50100",
        user=None,
        coupon_code=code,
    )
