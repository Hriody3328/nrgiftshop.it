"""The bulk in-flight hook (FX1 7): one query, the same rule as the per-order check, and the
deliveries card state that uses it."""

import pytest

from apps.orders import hooks, portal_selectors
from apps.orders.models import Order
from apps.orders.tests.svc import confirmed_c_express
from apps.payments.hooks import has_payment_in_flight, in_flight_order_ids
from apps.payments.models import AttemptStatus, PaymentAttempt
from apps.payments.tests.helpers import balance_order, start

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


def express(owner, staff, stocked) -> Order:
    return confirmed_c_express(owner, staff, stocked)


def test_the_bulk_hook_is_registered_and_matches_the_per_order_rule(owner, staff, stocked):
    idle = balance_order(owner, staff, stocked)
    busy = balance_order(owner, staff, stocked)
    PaymentAttempt.objects.filter(pk=start(busy, "balance").pk).update(
        status=AttemptStatus.CAPTURING
    )
    ids = [idle.pk, busy.pk]
    assert in_flight_order_ids(ids) == hooks.fire_in_flight_ids(ids) == {busy.pk}
    assert {o for o in ids if has_payment_in_flight(Order.objects.get(pk=o))} == {busy.pk}
    assert hooks.fire_in_flight_ids([]) == set()


def test_the_bulk_hook_is_one_query(owner, staff, stocked, django_assert_num_queries):
    order = balance_order(owner, staff, stocked)
    with django_assert_num_queries(1):
        in_flight_order_ids([order.pk, 999999])


def test_deliveries_rows_carry_in_flight_and_the_request_state(
    owner, staff, stocked, django_assert_max_num_queries
):
    idle = express(owner, staff, stocked)
    busy = express(owner, staff, stocked)
    PaymentAttempt.objects.filter(pk=start(busy, "balance").pk).update(status=AttemptStatus.PENDING)
    with django_assert_max_num_queries(3):
        rows = {r.order.pk: r for r in portal_selectors.deliveries()}
    assert rows[busy.pk].in_flight and not rows[idle.pk].in_flight
    assert rows[busy.pk].state(role="owner", viewer=owner).in_flight
    assert not rows[idle.pk].state(role="owner", viewer=owner).in_flight
    assert not rows[idle.pk].state(role="owner", viewer=owner).request_open


def test_the_manual_and_the_paypal_late_statuses_are_one_tuple():
    from apps.orders.tokens import LATE_REFUND_STATUSES
    from apps.payments.services.refunds import LATE_STATUSES

    assert LATE_STATUSES is LATE_REFUND_STATUSES
