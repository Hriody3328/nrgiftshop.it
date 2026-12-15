"""Real-thread races on PostgreSQL: order numbers, the last unit, the hoarding limit, lock order
(T04, T09c, T30, V18, V25). Each thread has its own connection and closes it when done."""

import threading
from collections.abc import Callable
from typing import Any

import pytest
from django.db import connection

from apps.orders.errors import LimitReached
from apps.orders.models import Order
from apps.orders.pin import pin_for
from apps.orders.services import lifecycle
from apps.orders.tests.svc import assert_stock_ok, items_of, paypal_in, place, stock_up
from apps.stock.errors import ShortStockError
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_ready")]
TIMEOUT = 30


def run_threads(*fns: Callable[[], Any]) -> list[Any]:
    """Start every function together; return its result or the exception it raised."""
    out: list[Any] = [None] * len(fns)
    barrier = threading.Barrier(len(fns))

    def worker(i: int, fn: Callable[[], Any]) -> None:
        try:
            barrier.wait(TIMEOUT)
            out[i] = fn()
        except Exception as exc:
            out[i] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(TIMEOUT)
        assert not t.is_alive(), "thread hung: deadlock?"
    return out


def test_t30_order_numbers_are_unique_under_concurrency(owner, variant):
    stock_up(owner, variant, 50)
    results = run_threads(
        *[
            lambda i=i: place((variant, 1), ip=f"ip-{i}", session=f"s-{i}", email=f"b{i}@x.test")
            for i in range(10)
        ]
    )
    assert all(not isinstance(r, Exception) for r in results), results
    numbers = list(Order.objects.values_list("number", flat=True))
    assert len(numbers) == len(set(numbers)) == 10
    assert VariantStock.objects.get(variant=variant).reserved == 10
    assert_stock_ok()


def test_t04_two_buyers_for_the_last_unit_create_exactly_one_order(owner, variant):
    stock_up(owner, variant, 1)
    results = run_threads(
        lambda: place((variant, 1), ip="ip-a", session="s-a", email="a@x.test"),
        lambda: place((variant, 1), ip="ip-b", session="s-b", email="b@x.test"),
    )
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(errors) == 1 and isinstance(errors[0], ShortStockError)
    assert Order.objects.count() == 1
    row = VariantStock.objects.get(variant=variant)
    assert (row.on_hand, row.reserved) == (1, 1)
    assert_stock_ok()


def test_t09c_parallel_placements_from_one_ip_stop_at_the_open_order_limit(owner, variant):
    stock_up(owner, variant, 50)
    results = run_threads(
        *[
            lambda i=i: place((variant, 1), ip="same-ip", session=f"s-{i}", email=f"c{i}@x.test")
            for i in range(6)
        ]
    )
    refused = [r for r in results if isinstance(r, LimitReached)]
    assert len(refused) == 3, results
    assert Order.objects.filter(placed_ip_key="same-ip").count() == 3
    assert_stock_ok()


def test_parallel_deliveries_with_reversed_variant_sets_do_not_deadlock(
    owner, staff, variant, variant2
):
    stock_up(owner, variant, 30)
    stock_up(owner, variant2, 30)
    first = place(items=items_of((variant, 2), (variant2, 3)), delivery="pickup", ip="i1").order
    second = place(
        items=items_of((variant2, 4), (variant, 5)),
        delivery="pickup",
        ip="i2",
        session="s2",
        email="two@x.test",
    ).order
    for o in (first, second):
        paypal_in(o, o.total)
        lifecycle.ready(o, actor=staff)

    def deliver(o: Order) -> Callable[[], Any]:
        # The first verified payment rotates the link, and a pickup order gets a new PIN.
        version = Order.objects.values_list("pin_version", flat=True).get(pk=o.pk)
        return lambda: lifecycle.deliver(o, actor=staff, pin=pin_for(o.pk, version))

    results = run_threads(deliver(first), deliver(second))
    assert all(not isinstance(r, Exception) for r in results), results
    assert {o.status for o in Order.objects.all()} == {"delivered"}
    assert VariantStock.objects.get(variant=variant).on_hand == 23
    assert VariantStock.objects.get(variant=variant2).on_hand == 23
    assert_stock_ok()
