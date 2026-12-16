import pytest

from apps.orders.tests.conftest import (  # noqa: F401  (fixtures shared with plan-005 tests)
    category,
    customer,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
    variant2,
)
from integrations.paypal.fake import FakePayPalClient


@pytest.fixture(autouse=True)
def fake_paypal():
    FakePayPalClient.reset()
    yield FakePayPalClient
    FakePayPalClient.reset()


@pytest.fixture
def stocked(owner, variant):  # noqa: F811
    from apps.orders.tests.svc import stock_up

    stock_up(owner, variant, 40)
    return variant


@pytest.fixture
def spy():
    from apps.payments.tests.helpers import HookSpy

    s = HookSpy()
    yield s
    s.close()
