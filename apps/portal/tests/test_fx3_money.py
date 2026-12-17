"""Fix round 2 (FX3), money panel: a form issued before the latest password is refused (A)."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import time

import pytest

from apps.orders.models import OrderCredit
from apps.payments.tests.conftest import (  # noqa: F401  (fixtures shared with the payments tests)
    category,
    customer,
    fake_paypal,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
    variant2,
)
from apps.portal.tests.test_counter_sale import english  # noqa: F401
from apps.portal.tests.test_fx2_money import credit_data
from apps.portal.tests.test_money_panel_manual import (  # noqa: F401
    cash_order,
    form_fields,
    messages_of,
    money_url,
    owner_page,
    reauth,
    stocked,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
TOO_OLD = "This form is too old. Reopen the page and try again."


def test_a_form_issued_before_a_newer_password_writes_nothing(client, owner, cash_order):
    data = credit_data(client, owner, cash_order)
    time.sleep(0.05)
    reauth(client)  # the owner typed the password again after the page was shown
    response = client.post(money_url(cash_order), data, follow=True)
    assert TOO_OLD in messages_of(response)
    assert not OrderCredit.objects.exists()


def test_a_form_issued_after_the_password_is_accepted(client, owner, cash_order):
    client.force_login(owner)
    reauth(client)
    time.sleep(0.05)
    html = client.get(money_url(cash_order)).content.decode()
    data = {**form_fields(html, "credit"), "amount": "10.00", "reason": "price check"}
    client.post(money_url(cash_order), data, follow=True)
    assert OrderCredit.objects.filter(order=cash_order).count() == 1
