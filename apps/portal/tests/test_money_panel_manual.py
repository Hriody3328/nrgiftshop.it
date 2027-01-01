"""T43 / T43b: the money panel's credit, manual refund and reversal (owner + re-auth, staff 403,
a cash cancel finishes after the manual refund, only the allowed reason codes are offered)."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import re
import time
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.notify.models import NotificationOutbox
from apps.orders.models import Order, OrderCredit, OrderStatus, Payment
from apps.orders.services import ledger, lifecycle
from apps.orders.tests.svc import confirmed_c, stock_up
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
from apps.payments.tests.wp4_helpers import paid_a_order

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture(autouse=True)
def english(owner, staff):
    for user in (owner, staff):
        user.language = "en"
        user.save(update_fields=["language"])


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 40)
    return variant


def reauth(client) -> None:
    session = client.session
    session["account_authentication_methods_user"] = session["_auth_user_id"]
    session["account_authentication_methods"] = [
        {"method": "password", "at": time.time(), "reauthenticated": True}
    ]
    session.save()


def money_url(order) -> str:
    return reverse("portal:payments_order", kwargs={"number": order.number})


def form_fields(html: str, action: str, nth: int = 0) -> dict[str, str]:
    """The hidden fields of the `nth` form with `name="action" value="<action>"`, as a browser
    would post them from a fresh GET."""
    forms = [
        m.group(0)
        for m in re.finditer(r"<form\b.*?</form>", html, re.S)
        if f'name="action" value="{action}"' in m.group(0)
    ]
    block = forms[nth]
    return dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', block))


def messages_of(response) -> list[str]:
    return [str(m) for m in response.context["messages"]]


@pytest.fixture
def cash_order(owner, staff, stocked):
    """A Confirmed pay-later order (total 50.00) with 20.00 paid in cash."""
    order = confirmed_c(owner, staff, stocked)
    ledger.record_staff_payment(order, method="cash", amount=D("20.00"), actor=staff)
    return order


@pytest.fixture
def cancelling_cash(owner, staff, stocked):
    """Fully paid in cash, then cancelled by the owner: Cancelling, 50.00 to hand back."""
    order = confirmed_c(owner, staff, stocked)
    ledger.record_staff_payment(order, method="cash", amount=D("50.00"), actor=staff)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    order.refresh_from_db()
    assert order.status == OrderStatus.CANCELLING
    return order


def owner_page(client, owner, order) -> str:
    client.force_login(owner)
    if not client.session.get("account_authentication_methods"):
        reauth(client)  # one password per test: a second one would outdate an earlier page (FX3)
    return client.get(money_url(order)).content.decode()


# --- access ------------------------------------------------------------------------------------
def test_staff_gets_403_before_any_password_prompt(client, staff, cash_order):
    client.force_login(staff)
    assert client.get(money_url(cash_order)).status_code == 403
    for action in ("credit", "manual_refund", "reverse"):
        assert client.post(money_url(cash_order), {"action": action}).status_code == 403
    assert not OrderCredit.objects.exists()


def test_the_password_comes_before_the_form_even_on_get(client, owner, cash_order):
    client.force_login(owner)
    response = client.get(money_url(cash_order))
    assert response.status_code == 302 and "reauthenticate" in response["Location"]


def test_page_pages_are_not_cached_and_keep_the_referrer_policy(client, owner, cash_order):
    client.force_login(owner)
    reauth(client)
    response = client.get(money_url(cash_order))
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "same-origin"
    assert '<meta name="referrer" content="same-origin">' in response.content.decode()


# --- the forms on the page ---------------------------------------------------------------------
def test_page_has_the_three_forms_with_fresh_keys(client, owner, cash_order):
    html = owner_page(client, owner, cash_order)
    assert "Credit" in html and "Reverse a payment" in html
    credit = form_fields(html, "credit")
    reverse_form = form_fields(html, "reverse")
    assert credit["expected_balance"] == "30.00" and credit["expected_paid"] == "20.00"
    assert reverse_form["expected_row_left"] == "20.00" and reverse_form["payment"]
    assert credit["form_key"] != reverse_form["form_key"]
    again = client.get(money_url(cash_order)).content.decode()
    assert form_fields(again, "credit")["form_key"] != credit["form_key"]  # fresh on every GET


def test_a_live_confirmed_order_offers_no_manual_refund_code(client, owner, cash_order):
    html = owner_page(client, owner, cash_order)
    assert "No manual refund fits this order now." in html
    assert 'name="action" value="manual_refund"' not in html


def test_only_the_allowed_reason_codes_are_offered(client, owner, cancelling_cash):
    html = owner_page(client, owner, cancelling_cash)
    block = html[html.index('name="action" value="manual_refund"') :]
    form = block[: block.index("</form>")]
    assert 'name="reason_code" value="cancel"' in form  # one code only: nothing to choose
    for other in ("refused", "late", "correction"):
        assert f'value="{other}"' not in form


def test_the_page_says_what_the_money_needs_and_opens_that_form(
    client, owner, cash_order, cancelling_cash
):
    page = " ".join(owner_page(client, owner, cash_order).split())
    assert "The customer still has to pay <strong>€30.00</strong>." in page
    assert '<details class="pm-more" open>' not in page
    assert "PayPal history" not in page and "No attempts" not in page  # no empty boxes
    page = " ".join(client.get(money_url(cancelling_cash)).content.decode().split())
    assert "<strong>€50.00</strong> still has to go back to the customer." in page
    opened = page.split('<details class="pm-more" open>')
    assert len(opened) == 2 and "Refund cash / card / bank" in opened[1].split("</summary>")[0]
    # the amount starts empty (money never leaves with one tap); a chip holds the whole of it
    form = opened[1].split("</form>")[0]
    assert re.search(r'<input type="text" name="amount"[^>]*>', form)
    assert "value=" not in re.search(r'<input type="text" name="amount"[^>]*>', form).group(0)
    assert 'data-pm-fill="50.00"' in form


def test_paypal_money_is_not_offered_to_the_manual_forms(client, owner, stocked):
    order, _capture, _att = paid_a_order(stocked)
    html = owner_page(client, owner, order)
    assert 'name="action" value="reverse"' not in html
    assert 'name="action" value="manual_refund"' not in html


# --- credit ------------------------------------------------------------------------------------
def test_owner_records_a_credit(client, owner, cash_order):
    html = owner_page(client, owner, cash_order)
    data = {**form_fields(html, "credit"), "amount": "10.00", "reason": "small damage"}
    response = client.post(money_url(cash_order), data, follow=True)
    assert "The credit was recorded." in messages_of(response)
    credit = OrderCredit.objects.get(order=cash_order)
    assert credit.amount == D("10.00") and credit.reason == "small damage"


def test_credit_needs_a_reason_and_all_guard_fields(client, owner, cash_order):
    html = owner_page(client, owner, cash_order)
    fields = form_fields(html, "credit")
    client.post(money_url(cash_order), {**fields, "amount": "5.00", "reason": " "}, follow=True)
    for name in ("expected_balance", "expected_paid", "form_key"):
        partial = {k: v for k, v in fields.items() if k != name}
        client.post(money_url(cash_order), {**partial, "amount": "5.00", "reason": "x"})
    assert not OrderCredit.objects.exists()


# --- manual refund -----------------------------------------------------------------------------
def test_a_cash_cancel_finishes_after_the_manual_refund(client, owner, cancelling_cash):
    html = owner_page(client, owner, cancelling_cash)
    data = {
        **form_fields(html, "manual_refund"),
        "amount": "50.00",
        "reason_code": "cancel",
        "reason": "gave the cash back",
    }
    response = client.post(money_url(cancelling_cash), data, follow=True)
    assert "The refund was recorded." in messages_of(response)
    assert Order.objects.get(pk=cancelling_cash.pk).status == OrderStatus.CANCELLED
    refund = Payment.objects.get(order=cancelling_cash, kind="refund")
    assert refund.amount == D("50.00") and refund.method == "cash"
    assert OrderCredit.objects.filter(order=cancelling_cash).count() == 1


def test_a_refund_with_a_code_that_does_not_fit_is_refused(client, owner, cancelling_cash):
    html = owner_page(client, owner, cancelling_cash)
    data = {
        **form_fields(html, "manual_refund"),
        "amount": "10.00",
        "reason_code": "late",
        "reason": "x",
    }
    response = client.post(money_url(cancelling_cash), data, follow=True)
    assert "This refund reason does not fit the order as it is now." in messages_of(response)
    assert not Payment.objects.filter(order=cancelling_cash, kind="refund").exists()


def test_manual_refund_mails_the_customer_once_and_credit_and_reversal_send_none(
    client, owner, cancelling_cash
):
    html = owner_page(client, owner, cancelling_cash)
    data = {
        **form_fields(html, "manual_refund"),
        "amount": "50.00",
        "reason_code": "cancel",
        "reason": "cash back",
    }
    client.post(money_url(cancelling_cash), data)
    client.post(money_url(cancelling_cash), data)  # a double tap
    assert NotificationOutbox.objects.filter(template="order_manual_refunded").count() == 1


def test_credit_and_reversal_send_no_money_mail(client, owner, cash_order):
    html = owner_page(client, owner, cash_order)
    client.post(
        money_url(cash_order),
        {**form_fields(html, "credit"), "amount": "5.00", "reason": "x"},
    )
    html = client.get(money_url(cash_order)).content.decode()
    client.post(
        money_url(cash_order),
        {**form_fields(html, "reverse"), "amount": "5.00", "reason": "typo"},
    )
    assert OrderCredit.objects.count() == 1
    assert Payment.objects.filter(order=cash_order, kind="reversal").count() == 1
    assert not NotificationOutbox.objects.filter(template="order_manual_refunded").exists()


# --- reversal ----------------------------------------------------------------------------------
def test_owner_reverses_part_of_a_payment(client, owner, cash_order):
    html = owner_page(client, owner, cash_order)
    data = {**form_fields(html, "reverse"), "amount": "8.00", "reason": "keyed the wrong amount"}
    response = client.post(money_url(cash_order), data, follow=True)
    assert "The payment was reversed." in messages_of(response)
    rev = Payment.objects.get(order=cash_order, kind="reversal")
    assert rev.amount == D("8.00") and rev.method == "cash"
    after = client.get(money_url(cash_order)).content.decode()
    assert form_fields(after, "reverse")["expected_row_left"] == "12.00"


def test_a_payment_of_another_order_is_a_404(client, owner, staff, stocked, cash_order):
    other = confirmed_c(owner, staff, stocked)
    row = ledger.record_staff_payment(other, method="cash", amount=D("5.00"), actor=staff)
    html = owner_page(client, owner, cash_order)
    data = {**form_fields(html, "reverse"), "payment": str(row.pk), "amount": "1.00", "reason": "x"}
    assert client.post(money_url(cash_order), data).status_code == 404
    assert not Payment.objects.filter(kind="reversal").exists()
