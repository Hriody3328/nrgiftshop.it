"""Counter sale (V27), guest tokens and grants (O11, V22, T22b logic), can_view, hooks."""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone

from apps.accounts.models import CustomerProfile
from apps.catalogue import hooks as catalogue_hooks
from apps.core import tick_registry
from apps.orders import checks, hooks, tokens
from apps.orders.errors import (
    CouponRefused,
    PaymentRefused,
    PermissionDeniedError,
    QuoteRefused,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderLine, OrderLineCost
from apps.orders.pin import pin_for
from apps.orders.pricing import QuoteItem
from apps.orders.selectors import can_view
from apps.orders.services import lifecycle
from apps.orders.services.access import issue_token, rotate_token
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.tests.svc import (
    assert_stock_ok,
    confirmed_c,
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
    stock_up(owner, variant, 5)
    return variant


def counts(variant) -> tuple[int, int]:
    row = VariantStock.objects.get(variant=variant)
    return row.on_hand, row.reserved


# --- counter sale ----------------------------------------------------------------------------
def test_counter_sale_is_delivered_at_once_with_one_payment_equal_to_the_total(stocked, staff):
    o = create_counter_sale([QuoteItem(stocked.pk, 2)], CounterPayment("cash"), actor=staff)
    assert (o.channel, o.status, o.total, o.shipping_fee) == ("store", "delivered", D("50.00"), 0)
    assert o.created_by_id == staff.pk and o.delivered_at and o.email is None
    pay = o.payments.get()
    assert (pay.method, pay.kind, pay.amount, pay.recorded_by_id) == (
        "cash",
        "payment",
        D("50.00"),
        staff.pk,
    )
    assert counts(stocked) == (3, 0) and not StockReservation.objects.exists()
    cost = OrderLineCost.objects.get(order_line__order=o)
    assert (cost.cost_total, cost.profit) == (D("10.00"), D("40.00"))
    assert OrderLine.objects.get(order=o).sku == stocked.sku
    assert_stock_ok()


def test_counter_sale_drain_scenario_is_refused_and_changes_nothing(stocked, staff):
    place((stocked, 5), option="A")  # reserves all 5 units for another order
    assert counts(stocked) == (5, 5)
    orders_before = Order.objects.count()
    with pytest.raises(ShortStockError):
        create_counter_sale([QuoteItem(stocked.pk, 2)], CounterPayment("cash"), actor=staff)
    assert counts(stocked) == (5, 5) and Order.objects.count() == orders_before
    assert_stock_ok()


def test_counter_sale_payment_and_input_rules(stocked, staff, customer):
    item = [QuoteItem(stocked.pk, 1)]
    with pytest.raises(ValidationFailed):
        create_counter_sale(item, CounterPayment("bank_transfer"), actor=staff)
    with pytest.raises(PaymentRefused):
        create_counter_sale(item, CounterPayment("paypal"), actor=staff)
    with pytest.raises(PermissionDeniedError):
        create_counter_sale(item, CounterPayment("cash"), actor=customer)
    with pytest.raises(CouponRefused):  # a code with no coupon provider registered
        create_counter_sale(item, CounterPayment("cash"), actor=staff, coupon_code="X")
    with pytest.raises(QuoteRefused):
        create_counter_sale([], CounterPayment("cash"), actor=staff)
    with pytest.raises(QuoteRefused):
        create_counter_sale([QuoteItem(999999, 1)], CounterPayment("cash"), actor=staff)
    assert Order.objects.count() == 0 and counts(stocked) == (5, 0)


def test_counter_sale_to_a_linked_customer_grants_verified_and_store_orders_stay_final(
    stocked, staff, owner
):
    buyer = make_customer()
    with pytest.raises(PermissionDeniedError):  # only an owner may link a customer
        create_counter_sale(
            [QuoteItem(stocked.pk, 1)],
            CounterPayment("cash"),
            actor=staff,
            customer=buyer,
        )
    o = create_counter_sale(
        [QuoteItem(stocked.pk, 1)],
        CounterPayment("card_terminal", "SLIP-1"),
        actor=owner,
        customer=buyer,
    )
    assert CustomerProfile.objects.get(user=buyer).verified
    with pytest.raises(TransitionRefused):
        lifecycle.start_cancel(o, actor=staff, reason="oops")  # no transition at all


# --- tokens and grants ---------------------------------------------------------------------
def test_token_verify_expiry_and_only_the_hash_is_kept(stocked):
    placed = place((stocked, 1))
    o, raw = placed.order, placed.raw_token
    assert raw and raw not in o.access_token_hash and len(o.access_token_hash) == 64
    ok = tokens.verify_token
    assert ok(o.access_token_hash, None, raw)
    assert not ok(o.access_token_hash, None, "wrong") and not ok(o.access_token_hash, None, "")
    assert not ok("", None, raw) and not ok(o.access_token_hash, None, None)
    assert not ok(o.access_token_hash, timezone.now(), raw)  # expired


def test_final_status_sets_the_30_day_token_expiry(stocked, staff):
    from apps.orders.services.expiry import expire_due

    o = place((stocked, 1)).order
    assert o.token_expires_at is None
    Order.objects.filter(pk=o.pk).update(expires_at=timezone.now())
    expire_due()
    o.refresh_from_db()
    assert o.status == "expired"
    assert 29 <= (o.token_expires_at - timezone.now()).days <= 30


def test_t22b_rotation_kills_the_old_token_and_the_old_session_grant(stocked):
    placed = place((stocked, 1))
    o = placed.order
    session: dict = {}
    tokens.set_grant(session, o.pk, o.access_token_hash)
    assert tokens.has_grant(session, o.pk, o.access_token_hash)
    assert not tokens.has_grant(session, o.pk + 1, o.access_token_hash)  # one order only
    new_raw = rotate_token(o)
    o.refresh_from_db()
    assert not tokens.verify_token(o.access_token_hash, None, placed.raw_token)
    assert tokens.verify_token(o.access_token_hash, None, new_raw)
    assert not tokens.has_grant(session, o.pk, o.access_token_hash)  # old grant is dead
    # a session value survives a JSON round trip (lists, string keys)
    import json

    tokens.set_grant(session, o.pk, o.access_token_hash)
    again = json.loads(json.dumps(session))
    assert tokens.has_grant(again, o.pk, o.access_token_hash)
    with mock.patch(
        "apps.orders.tokens.timezone.now", return_value=timezone.now().replace(year=2099)
    ):
        assert not tokens.has_grant(session, o.pk, o.access_token_hash)  # grants expire


def test_resend_bumps_the_pin_of_an_open_pickup_order(owner, staff, stocked):
    o = confirmed_c(owner, staff, stocked)
    before = pin_for(o.pk, o.pin_version)
    rotate_token(o)
    o.refresh_from_db()
    assert o.pin_version == 1 and pin_for(o.pk, o.pin_version) != before


def test_email_match_is_normalised():
    assert tokens.email_matches("Buyer@Example.test", " buyer@example.TEST ")
    assert not tokens.email_matches("a@x.test", "b@x.test")
    assert not tokens.email_matches(None, "a@x.test")


def test_issue_token_only_for_an_order_without_one(stocked):
    o = place((stocked, 1)).order
    with pytest.raises(ValueError, match="rotate"):
        issue_token(o)
    Order.objects.filter(pk=o.pk).update(access_token_hash="")
    raw = issue_token(o.pk)
    o.refresh_from_db()
    assert o.access_token_hash == tokens.hash_token(raw)


class Req:
    def __init__(self, user=None, session=None):
        self.user = user or AnonymousUser()
        self.session = session if session is not None else {}


def test_can_view_is_the_owner_account_or_a_fresh_grant(stocked):
    owner_user = make_customer()
    other = make_customer()
    mine = place((stocked, 1), user=owner_user).order
    assert can_view(Req(owner_user), mine) and not can_view(Req(other), mine)
    assert not can_view(Req(), mine)
    guest = place((stocked, 1), ip="i2", session="s2").order
    req = Req()
    assert not can_view(req, guest)
    tokens.set_grant(req.session, guest.pk, guest.access_token_hash)
    assert can_view(req, guest) and not can_view(req, mine)
    assert not can_view(object(), guest)  # no user, no session


# --- registrations -------------------------------------------------------------------------
def test_registrations_exist():
    task = tick_registry.get_task("orders_expire_due")
    assert task is not None and task.every.total_seconds() == 60
    assert task.max_age.total_seconds() == 600
    _, blockers = catalogue_hooks.registered_hooks()
    from apps.orders.catalogue_hooks import variants_on_orders

    assert variants_on_orders in blockers
    from apps.orders.transitions import on_ledger_changed

    assert on_ledger_changed in hooks.registered_hooks()[2]


def test_catalogue_delete_blocker_sees_variants_on_orders(stocked, variant2):
    place((stocked, 1))
    assert catalogue_hooks.delete_blockers([stocked.pk])
    from apps.orders.catalogue_hooks import variants_on_orders

    assert variants_on_orders([variant2.pk]) == [] and variants_on_orders([]) == []


def test_system_check_needs_handlers_once_payments_is_installed():
    saved = hooks.registered_hooks()
    hooks.clear_hooks()
    try:
        with mock.patch.object(checks, "_payments_installed", return_value=False):
            assert checks.check_payment_hooks(None) == []
        with mock.patch.object(checks, "_payments_installed", return_value=True):
            assert [e.id for e in checks.check_payment_hooks(None)] == ["orders.E001"]
            hooks.register_has_payment_in_flight(lambda order: False)
            hooks.register_void_open_attempts(lambda order, reason: None)
            assert checks.check_payment_hooks(None) == []
    finally:
        hooks.restore_hooks(saved)


def test_checkout_gate_fails_while_things_are_missing(settings):
    settings.ORDERS_CHECKOUT_OPEN = False
    assert checks.check_checkout_gate(None) == []
    settings.ORDERS_CHECKOUT_OPEN = True
    errors = checks.check_checkout_gate(None)
    assert errors and {e.id for e in errors} == {"orders.E002"}
    # plan-008 Build A replaced every order-screen stub: that gap is gone (T13).
    assert not any("plan-008" in e.msg and "fulfilment privacy" not in e.msg for e in errors)


def test_go_live_gaps_keep_the_payments_lines_without_registered_checks():
    saved = hooks.registered_hooks()
    hooks.clear_hooks()
    try:
        gaps = checks.go_live_gaps()
        assert any("PayPal" in g for g in gaps) and any("staff-money" in g for g in gaps)
        hooks.register_go_live_check(lambda: ["x is missing"])
        assert "x is missing" in checks.go_live_gaps()
    finally:
        hooks.restore_hooks(saved)


def test_a_partly_returned_order_gets_a_fresh_link_that_still_works(stocked):
    o = place((stocked, 1)).order
    Order.objects.filter(pk=o.pk).update(
        status="partially_returned", token_expires_at=timezone.now() - timedelta(days=1)
    )
    rotate_token(o)
    o.refresh_from_db()
    assert 29 <= (o.token_expires_at - timezone.now()).days <= 30
