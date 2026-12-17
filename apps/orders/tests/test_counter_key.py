"""T08: counter sale `sale_key` (R3): replay, lookup before quote, race, CHECKs, lock prefix."""

import threading
from decimal import Decimal
from unittest import mock
from uuid import uuid4

import pytest
from django.db import connection

from apps.catalogue.models import Variant
from apps.orders.errors import ValidationFailed
from apps.orders.models import Order, Payment
from apps.orders.pricing import QuoteItem
from apps.orders.services import counter
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.tests.svc import assert_stock_ok, stock_up
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 5)
    return variant


def sell(stocked, actor, key, **kw):
    return create_counter_sale(
        [QuoteItem(stocked.pk, 2)], CounterPayment("cash"), actor=actor, sale_key=key, **kw
    )


def test_a_replay_returns_the_same_order_with_one_payment_and_stock_taken_once(stocked, staff):
    key = uuid4().hex
    first = sell(stocked, staff, key)
    again = sell(stocked, staff, key)
    assert again.pk == first.pk and Order.objects.count() == 1
    assert Payment.objects.filter(order=first).count() == 1
    assert VariantStock.objects.get(variant=stocked).on_hand == 3
    assert first.checkout_key == f"store:{staff.pk}:{key}" and len(first.checkout_key) <= 64
    assert first.channel == "store" and first.status == "delivered"
    assert_stock_ok()


def test_a_replay_survives_a_price_change_between_the_calls(stocked, staff):
    key = str(uuid4())  # the dashed form is accepted and stored as hex
    first = sell(stocked, staff, key, expected_total=D("50.00"))
    Variant.objects.filter(pk=stocked.pk).update(price=D("30.00"))  # e.g. the offer ended
    again = sell(stocked, staff, key, expected_total=D("50.00"))  # lookup comes before the quote
    assert again.pk == first.pk and again.total == D("50.00")
    assert Payment.objects.filter(order=first).get().amount == D("50.00")


def test_another_actor_with_the_same_key_makes_a_second_order(stocked, staff, owner):
    key = uuid4().hex
    a = sell(stocked, staff, key)
    b = sell(stocked, owner, key)
    assert a.pk != b.pk and Order.objects.count() == 2


def test_without_a_key_every_call_is_a_new_sale_and_the_key_is_null(stocked, staff):
    a = sell(stocked, staff, "")
    b = sell(stocked, staff, "")
    assert a.pk != b.pk and a.checkout_key is None


@pytest.mark.parametrize("bad", ["abc", "not-a-uuid", "z" * 32])
def test_the_key_must_be_a_uuid(stocked, staff, bad):
    with pytest.raises(ValidationFailed) as err:
        sell(stocked, staff, bad)
    assert "sale_key" in err.value.errors and not Order.objects.exists()


def test_the_advisory_lock_uses_the_sk_prefix_before_the_lookup(stocked, staff):
    key = uuid4().hex
    with mock.patch.object(counter, "_advisory_locks", wraps=counter._advisory_locks) as spy:
        sell(stocked, staff, key)
    spy.assert_called_once_with([key], prefix="sk:")


@pytest.mark.django_db(transaction=True)
def test_two_threads_with_one_key_make_one_order(stocked, staff):
    key = uuid4().hex
    out: list[object] = [None, None]
    barrier = threading.Barrier(2)

    def worker(i: int) -> None:
        try:
            barrier.wait(30)
            out[i] = sell(stocked, staff, key)
        except Exception as exc:
            out[i] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
        assert not t.is_alive()
    assert all(isinstance(r, Order) for r in out), out
    assert out[0].pk == out[1].pk  # type: ignore[union-attr]
    assert Order.objects.count() == 1 and Payment.objects.count() == 1
    assert VariantStock.objects.get(variant=stocked).on_hand == 3
