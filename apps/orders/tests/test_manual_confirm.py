"""Plan-022: the Manual confirm switch. Off = only the full online payment confirms an order.

Covers the service refusals, the Payments guard (R1-1, R1-3), `bc_new` (R1-15) and the
two-connection race with `place_order` (R1-2)."""

import threading
from decimal import Decimal

import pytest
from django.db import connection

from apps.orders.errors import TransitionRefused
from apps.orders.models import Order
from apps.orders.portal_selectors import order_list
from apps.orders.services import lifecycle
from apps.orders.tests.svc import make_customer, paypal_in, place, stock_up
from apps.shop.errors import ValidationFailed
from apps.shop.models import ShopSettings
from apps.shop.services import settings as shop_settings

D = Decimal
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_ready")]


def _off() -> None:
    """Flip the switch in the DB (one UPDATE: the CHECK wants B and C off at the same time)."""
    ShopSettings.objects.filter(pk=1).update(
        manual_confirm_enabled=False, option_b_enabled=False, option_c_enabled=False
    )


def _input(**kw):
    base = {
        "option_b_enabled": False,
        "option_c_enabled": False,
        "manual_confirm_enabled": False,
        "deposit_pct": 30,
        "deposit_min": D("10.00"),
        "deposit_full_below": D("0.00"),
        "pay_later_limit": D("150.00"),
        "purchase_rates_include_vat": True,
        "cod_caps": "",
    }
    return shop_settings.PaymentsInput(**{**base, **kw})


def _save(owner, **kw):
    row = ShopSettings.objects.get(pk=1)
    return shop_settings.update_payments(
        actor=owner, loaded_at=row.payments_updated_at, data=_input(**kw)
    )


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 50)
    return variant


def _c_order(stocked, ip="i1"):
    return place(
        (stocked, 1), option="C", delivery="pickup", user=make_customer(verified=True), ip=ip
    ).order


def test_db_check_refuses_b_or_c_with_the_switch_off(db):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        ShopSettings.objects.filter(pk=1).update(manual_confirm_enabled=False)


def test_confirm_c_is_refused_when_off(owner, staff, stocked):
    order = _c_order(stocked)
    _off()
    with pytest.raises(TransitionRefused):
        lifecycle.confirm_c(order, actor=staff)
    order.refresh_from_db()
    assert order.status == "new"


def test_confirm_c_works_when_on(owner, staff, stocked):
    order = _c_order(stocked)
    assert lifecycle.confirm_c(order, actor=staff).status == "confirmed"


def test_switch_to_c_is_refused_when_off(owner, stocked):
    order = place((stocked, 1), option="A", delivery="pickup", user=make_customer()).order
    _off()
    with pytest.raises(TransitionRefused):
        lifecycle.switch_to_c(order, actor=owner, reason="phone call")


def test_switch_to_c_is_refused_when_option_c_is_off(owner, stocked):
    order = place((stocked, 1), option="A", delivery="pickup", user=make_customer()).order
    ShopSettings.objects.filter(pk=1).update(option_c_enabled=False)
    with pytest.raises(TransitionRefused):
        lifecycle.switch_to_c(order, actor=owner, reason="phone call")


def test_option_a_still_auto_confirms_with_the_switch_off(owner, stocked):
    order = place((stocked, 1), option="A", delivery="pickup", user=make_customer()).order
    _off()
    paid = paypal_in(order, order.total)
    assert paid.status == "confirmed"


def test_deposit_alert_only_when_on(owner, stocked):
    from unittest import mock

    with mock.patch("apps.orders.transitions.alert_portal_users") as alert:
        on = place((stocked, 2), option="B", delivery="pickup", user=make_customer(), ip="i2").order
        paypal_in(on, on.deposit_amount)
        assert alert.call_count == 1
        off = place(
            (stocked, 2), option="B", delivery="pickup", user=make_customer(), ip="i3"
        ).order
        _off()  # a legacy B order that survived
        paypal_in(off, off.deposit_amount)
        assert alert.call_count == 1


def test_guard_refuses_turning_off_while_a_new_c_order_waits(owner, stocked):
    _c_order(stocked)
    with pytest.raises(ValidationFailed) as exc:
        _save(owner)
    assert "1 deposit or pay-later order" in exc.value.errors["manual_confirm_enabled"][0]
    assert ShopSettings.objects.get(pk=1).manual_confirm_enabled is True


def test_guard_allows_off_when_no_b_c_order_waits(owner, staff, stocked):
    order = _c_order(stocked)
    lifecycle.confirm_c(order, actor=staff)  # Confirmed no longer blocks
    row = _save(owner)
    assert row.manual_confirm_enabled is False and row.option_c_enabled is False


def test_guard_counts_cancelling_from_new(owner, stocked):
    order = place((stocked, 2), option="B", delivery="pickup", user=make_customer(), ip="i2").order
    paypal_in(order, order.deposit_amount)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    order.refresh_from_db()
    assert order.status == "cancelling" and order.previous_status == "new"
    with pytest.raises(ValidationFailed):
        _save(owner)
    # an abort back to New is refused once the switch is off
    _off()
    with pytest.raises(TransitionRefused):
        lifecycle.abort_cancel(order, actor=owner, reason="changed mind")


def test_bc_new_filter_lists_the_blocking_orders(owner, stocked):
    c = _c_order(stocked)
    place((stocked, 1), option="A", delivery="pickup", user=make_customer(), ip="i9")
    rows = list(order_list(tab="all", filters=("bc_new",)))
    assert [o.pk for o in rows] == [c.pk]


def test_off_with_b_or_c_on_is_a_field_error(owner):
    with pytest.raises(ValidationFailed) as exc:
        _save(owner, option_c_enabled=True)
    assert "option_c_enabled" in exc.value.errors


def test_place_order_and_the_off_save_do_not_overlap(owner, staff, stocked, monkeypatch):
    """R1-2: a C order that holds the settings share lock is visible to the guard of a save
    that started meanwhile, so the save is refused and no order is left without its button."""
    from apps.orders.services import placement

    inside, go = threading.Event(), threading.Event()
    real = placement.build_context

    def slow(*a, **kw):
        inside.set()
        assert go.wait(20)
        return real(*a, **kw)

    monkeypatch.setattr(placement, "build_context", slow)
    buyer = make_customer(verified=True)
    out: dict[str, object] = {}

    def do_place():
        try:
            out["placed"] = place((stocked, 1), option="C", delivery="pickup", user=buyer)
        except Exception as exc:
            out["placed"] = exc
        finally:
            connection.close()

    def do_save():
        try:
            out["saved"] = _save(owner)
        except Exception as exc:
            out["saved"] = exc
        finally:
            connection.close()

    t1 = threading.Thread(target=do_place)
    t1.start()
    assert inside.wait(20)
    t2 = threading.Thread(target=do_save)
    t2.start()
    t2.join(1.5)
    assert t2.is_alive(), "the save must wait for the placement (FOR SHARE vs FOR UPDATE)"
    go.set()
    t1.join(30)
    t2.join(30)
    assert not t1.is_alive() and not t2.is_alive()
    assert not isinstance(out["placed"], Exception), out["placed"]
    assert isinstance(out["saved"], ValidationFailed)
    assert ShopSettings.objects.get(pk=1).manual_confirm_enabled is True
    assert Order.objects.filter(payment_option="C", status="new").count() == 1
