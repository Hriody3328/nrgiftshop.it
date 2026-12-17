"""T43 / R2 / S04: every money-panel form is safe against a double tap and against the replay
allauth does after a re-authentication, and a stale page writes nothing."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

from decimal import Decimal

import pytest

from apps.orders.models import MoneyFormKey, Order, OrderCredit, OrderStatus, Payment
from apps.orders.services import ledger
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
from apps.portal.tests.test_money_panel_manual import (  # noqa: F401
    cancelling_cash,
    cash_order,
    english,
    form_fields,
    messages_of,
    money_url,
    owner_page,
    reauth,
    stocked,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
STALE = "The order changed. Reopen the page and check the amounts."
DONE = "This was already done."


def credit_data(client, owner, order, amount="10.00") -> dict:
    html = owner_page(client, owner, order)
    return {**form_fields(html, "credit"), "amount": amount, "reason": "price check"}


def refund_data(client, owner, order) -> dict:
    html = owner_page(client, owner, order)
    return {
        **form_fields(html, "manual_refund"),
        "amount": "30.00",
        "reason_code": "cancel",
        "reason": "cash back",
    }


def reverse_data(client, owner, order) -> dict:
    html = owner_page(client, owner, order)
    return {**form_fields(html, "reverse"), "amount": "8.00", "reason": "wrong amount"}


# --- a double tap writes one row ---------------------------------------------------------------
def test_double_submit_of_a_credit_writes_one_credit(client, owner, cash_order):
    data = credit_data(client, owner, cash_order)
    first = client.post(money_url(cash_order), data, follow=True)
    second = client.post(money_url(cash_order), data, follow=True)
    assert OrderCredit.objects.filter(order=cash_order).count() == 1
    assert "The credit was recorded." in messages_of(first)
    assert STALE in messages_of(second)  # the first tap moved the balance, so the page is stale
    assert MoneyFormKey.objects.filter(key=data["form_key"], action="credit").count() == 1


def test_double_submit_of_a_refund_writes_one_refund_and_one_credit(client, owner, cancelling_cash):
    data = refund_data(client, owner, cancelling_cash)
    client.post(money_url(cancelling_cash), data)
    second = client.post(money_url(cancelling_cash), data, follow=True)
    assert Payment.objects.filter(order=cancelling_cash, kind="refund").count() == 1
    assert OrderCredit.objects.filter(order=cancelling_cash).count() == 1
    assert STALE in messages_of(second)


def test_double_submit_of_a_reversal_writes_one_reversal(client, owner, cash_order):
    data = reverse_data(client, owner, cash_order)
    client.post(money_url(cash_order), data)
    second = client.post(money_url(cash_order), data, follow=True)
    assert Payment.objects.filter(order=cash_order, kind="reversal").count() == 1
    assert STALE in messages_of(second)


# --- stale expected values write nothing -------------------------------------------------------
def test_a_stale_page_writes_nothing_and_says_so(client, owner, staff, cash_order):
    data = credit_data(client, owner, cash_order)
    ledger.record_staff_payment(cash_order, method="cash", amount=D("5.00"), actor=staff)
    response = client.post(money_url(cash_order), data, follow=True)
    assert STALE in messages_of(response)
    assert not OrderCredit.objects.exists()
    assert not MoneyFormKey.objects.filter(key=data["form_key"]).exists()  # the key rolled back


def test_stale_row_left_refuses_a_reversal(client, owner, staff, cash_order):
    data = reverse_data(client, owner, cash_order)
    other = {**reverse_data(client, owner, cash_order), "amount": "1.00"}
    client.post(money_url(cash_order), other)  # row left changes under the first page
    response = client.post(money_url(cash_order), data, follow=True)
    assert STALE in messages_of(response)
    assert Payment.objects.filter(order=cash_order, kind="reversal").count() == 1


def test_a_stale_cancel_refund_does_not_finish_the_order_twice(client, owner, cancelling_cash):
    first = {**refund_data(client, owner, cancelling_cash), "amount": "50.00"}
    second = {**first, "form_key": "11111111-1111-4111-8111-111111111111"}  # new key, old page
    client.post(money_url(cancelling_cash), first)
    response = client.post(money_url(cancelling_cash), second, follow=True)
    assert STALE in messages_of(response)
    assert Payment.objects.filter(order=cancelling_cash, kind="refund").count() == 1
    assert Order.objects.get(pk=cancelling_cash.pk).status == OrderStatus.CANCELLED


# --- the allauth replay (R2) -------------------------------------------------------------------
def test_a_stale_post_is_stored_then_replayed_after_the_password_and_acts_once(
    client, owner, cash_order
):
    data = credit_data(client, owner, cash_order)
    # the re-auth window has passed: the POST is not executed, allauth keeps it
    session = client.session
    session["account_authentication_methods"] = []
    session.save()
    stale = client.post(money_url(cash_order), data)
    assert stale.status_code == 302 and "reauthenticate" in stale["Location"]
    assert not OrderCredit.objects.exists()
    # the password is entered; allauth replays the stored POST through the view: the page was
    # shown before this newer password, so it is refused (FX3 A)
    replay = client.post(stale["Location"], {"password": "pw-Str0ng!pass"}, follow=True)
    assert replay.status_code == 200
    assert not OrderCredit.objects.exists()
    # the same POST once more (a second replay, or a double tap): refused again
    reauth(client)
    again = client.post(money_url(cash_order), data, follow=True)
    assert "This form is too old. Reopen the page and try again." in messages_of(again)
    assert not OrderCredit.objects.exists()
    # a page opened after the password acts, once
    fresh = credit_data(client, owner, cash_order)
    client.post(money_url(cash_order), fresh, follow=True)
    assert OrderCredit.objects.filter(order=cash_order).count() == 1


def test_a_replay_with_old_values_is_refused_after_the_order_moved(
    client, owner, staff, cash_order
):
    data = credit_data(client, owner, cash_order)
    ledger.record_staff_payment(cash_order, method="cash", amount=D("5.00"), actor=staff)
    session = client.session
    session["account_authentication_methods"] = []
    session.save()
    stale = client.post(money_url(cash_order), data)
    client.post(stale["Location"], {"password": "pw-Str0ng!pass"}, follow=True)
    assert not OrderCredit.objects.exists()


def test_a_reused_key_is_shown_as_already_done(client, owner, cash_order, monkeypatch):
    """The key check runs after the stale check; when the values still match (a replay that
    arrives between the two), the service answers "already done" and the page says so."""
    from apps.orders.errors import Msg, StaleOrder
    from apps.portal.payments import views

    def reused(*args, **kwargs):
        raise StaleOrder(Msg(DONE))

    monkeypatch.setattr(views.ledger, "record_credit", reused)
    data = credit_data(client, owner, cash_order)
    assert DONE in messages_of(client.post(money_url(cash_order), data, follow=True))
