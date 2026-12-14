"""Order numbers: one global Postgres sequence -> NR-<year>-<6 digits>."""

import re
import threading

import pytest
from django.db import connection

from apps.orders.models import Order

from .factories import make_order

NUMBER = re.compile(r"^NR-\d{4}-\d{6,}$")


@pytest.mark.django_db
def test_numbers_follow_the_format_and_increase():
    first, second, third = make_order(), make_order(), make_order()
    for order in (first, second, third):
        assert NUMBER.match(order.number), order.number
    seq = [int(o.number.rsplit("-", 1)[1]) for o in (first, second, third)]
    assert seq[0] < seq[1] < seq[2]
    assert len({first.number, second.number, third.number}) == 3


@pytest.mark.django_db
def test_number_is_set_on_the_instance_and_in_the_database():
    order = make_order()
    assert Order.objects.get(pk=order.pk).number == order.number


@pytest.mark.django_db
def test_number_is_not_cut_past_six_digits():
    with connection.cursor() as cur:
        cur.execute("SELECT setval('orders_order_number_seq', 1234566)")
    order = make_order()
    assert order.number.endswith("-1234567")


@pytest.mark.django_db(transaction=True)
def test_numbers_are_unique_under_concurrency():
    numbers: list[str] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            for _ in range(5):
                order = make_order()
                with lock:
                    numbers.append(order.number)
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(numbers) == 40 and len(set(numbers)) == 40
