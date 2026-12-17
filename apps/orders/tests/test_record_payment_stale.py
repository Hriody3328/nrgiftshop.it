"""T07 service part: `expected_balance` is compared under the order lock (S04 a)."""

from decimal import Decimal

import pytest

from apps.orders.errors import StaleOrder, TransitionRefused
from apps.orders.models import Payment
from apps.orders.selectors import balance
from apps.orders.services import ledger
from apps.orders.tests.svc import confirmed_c, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def corder(owner, staff, variant):
    stock_up(owner, variant, 20)
    return confirmed_c(owner, staff, variant)  # total 50.00


def test_a_stale_expected_balance_is_refused_and_writes_nothing(corder, staff):
    with pytest.raises(StaleOrder) as err:
        ledger.record_staff_payment(
            corder, method="cash", amount=D("10"), actor=staff, expected_balance=D("40.00")
        )
    assert isinstance(err.value, TransitionRefused)
    assert not Payment.objects.filter(order=corder).exists()


def test_the_live_expected_balance_records_and_none_skips_the_check(corder, staff):
    ledger.record_staff_payment(
        corder, method="cash", amount=D("10"), actor=staff, expected_balance=D("50.00")
    )
    ledger.record_staff_payment(corder, method="cash", amount=D("5"), actor=staff)
    assert balance(corder).balance == D("35.00")


def test_a_double_submit_records_once(corder, staff):
    for attempt in range(2):
        if attempt == 0:
            ledger.record_staff_payment(
                corder, method="cash", amount=D("50"), actor=staff, expected_balance=D("50.00")
            )
        else:  # the replay carries the balance the page showed
            with pytest.raises(StaleOrder):
                ledger.record_staff_payment(
                    corder, method="cash", amount=D("50"), actor=staff, expected_balance=D("50.00")
                )
    assert Payment.objects.filter(order=corder).count() == 1
