"""Fix round 1 (FX2): the money panel's signed form age (M1), the clear-review guard, the counter
sale customer link behind a fresh password (L1), the replayed ticket, today's deliveries."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import time
from decimal import Decimal
from unittest import mock

import pytest
from django.urls import reverse

from apps.orders.models import Order, OrderCredit
from apps.orders.services import review
from apps.orders.services.cancel_request import request_cancellation
from apps.orders.tests.svc import confirmed_c_express, make_customer, stock_up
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
from apps.portal.tests.test_counter_sale import english, sale_post  # noqa: F401
from apps.portal.tests.test_money_panel_manual import (  # noqa: F401
    cash_order,
    form_fields,
    messages_of,
    money_url,
    owner_page,
    reauth,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
PASSWORD = "pw-Str0ng!pass"
TOO_OLD = "This form is too old. Reopen the page and try again."
STALE = "The order changed. Reopen the page and check the amounts."
SALE = "/portal/counter-sale/"
QUOTE = "/portal/counter-sale/quote/"


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 60)
    return variant


def wall(client) -> None:
    session = client.session
    session["account_authentication_methods"] = []
    session.save()


def abandon_then_replay(client, order, data, seconds) -> None:
    wall(client)
    stored = client.post(money_url(order), data)
    assert stored.status_code == 302 and "reauthenticate" in stored["Location"]
    with mock.patch("time.time", return_value=time.time() + seconds):
        again = client.get(money_url(order))
        assert again.status_code == 302 and "reauthenticate" in again["Location"]
        client.post(again["Location"], {"password": PASSWORD}, follow=True)


def credit_data(client, owner, order) -> dict:
    html = owner_page(client, owner, order)
    return {**form_fields(html, "credit"), "amount": "10.00", "reason": "price check"}


# --- M1: money panel ---------------------------------------------------------------------------
def test_an_abandoned_credit_replayed_after_15_minutes_writes_nothing(client, owner, cash_order):
    data = credit_data(client, owner, cash_order)
    abandon_then_replay(client, cash_order, data, 16 * 60)
    assert not OrderCredit.objects.exists()


def test_a_credit_replayed_within_the_window_is_refused_after_the_newer_password(
    client, owner, cash_order
):
    data = credit_data(client, owner, cash_order)
    abandon_then_replay(client, cash_order, data, 10 * 60)  # FX3 A: the page predates the password
    assert not OrderCredit.objects.exists()


def test_a_post_without_the_signed_field_or_with_another_orders_is_refused(
    client, owner, cash_order
):
    data = credit_data(client, owner, cash_order)
    for bad in ("", "x:y:z", None):
        sent = {**data}
        sent.pop("issued")
        if bad is not None:
            sent["issued"] = bad
        response = client.post(money_url(cash_order), sent, follow=True)
        assert TOO_OLD in messages_of(response)
    assert not OrderCredit.objects.exists()


def test_clear_review_refuses_when_the_order_now_carries_another_flag(client, owner, cash_order):
    review.flag_review(cash_order, "credit_capped")
    html = owner_page(client, owner, cash_order)
    data = {**form_fields(html, "clear"), "reason": "checked it"}
    review.clear_review(cash_order, actor=owner, reason="done elsewhere")
    review.flag_review(cash_order, "credit_capped")  # the same code, a new flag
    response = client.post(money_url(cash_order), data, follow=True)
    assert STALE in messages_of(response)
    assert Order.objects.get(pk=cash_order.pk).needs_review


def test_clear_review_clears_when_the_flag_is_the_one_shown(client, owner, cash_order):
    review.flag_review(cash_order, "first")
    html = owner_page(client, owner, cash_order)
    data = {**form_fields(html, "clear"), "reason": "checked it"}
    response = client.post(money_url(cash_order), data, follow=True)
    assert "The review flag was cleared." in messages_of(response)


def test_the_money_panel_post_answers_303(client, owner, cash_order):
    data = credit_data(client, owner, cash_order)
    assert client.post(money_url(cash_order), data).status_code == 303


# --- L1: counter sale customer link ------------------------------------------------------------
EXTRAS = "/portal/counter-sale/extras/?modal=1"
LINK = "/portal/counter-sale/extras/link/?modal=1"


def _dialog(client, url):
    return client.get(url, HTTP_HX_REQUEST="true").content.decode()


def test_owner_without_a_fresh_password_gets_a_link_not_the_search(client, owner):
    """Owner 2026-12-29: Customer and discount open in the dialog; the link asks the password
    there, never on another page."""
    client.force_login(owner)
    wall(client)
    page = client.get(SALE).content.decode()
    assert 'hx-get="/portal/counter-sale/extras/?modal=1"' in page and 'id="pe-modal"' in page
    assert 'hx-get="/portal/counter-sale/customers/"' not in page
    html = _dialog(client, EXTRAS)
    assert "Link a customer" in html and 'hx-get="/portal/counter-sale/extras/link/' in html
    assert 'hx-get="/portal/counter-sale/customers/"' not in html
    step = _dialog(client, LINK)  # the password comes in the dialog
    assert 'name="password_step"' in step and "<html" not in step
    assert 'hx-get="/portal/counter-sale/customers/"' not in step


def test_owner_with_a_fresh_password_gets_the_search(client, owner):
    client.force_login(owner)
    reauth(client)
    html = _dialog(client, EXTRAS)
    assert 'hx-get="/portal/counter-sale/customers/"' in html
    assert "Link a customer" not in html
    assert 'hx-get="/portal/counter-sale/customers/"' in _dialog(client, LINK)


def test_staff_dialog_has_only_the_discount_code(client, staff):
    client.force_login(staff)
    html = _dialog(client, EXTRAS + "&coupon_code=SAVE10")
    assert 'name="coupon"' in html and 'value="SAVE10"' in html
    assert "Customer account" not in html and "customers/" not in html
    assert client.get(LINK, HTTP_HX_REQUEST="true").status_code in (302, 403)


def test_the_dialog_on_a_direct_load_goes_back_to_the_sale(client, staff):
    client.force_login(staff)
    response = client.get("/portal/counter-sale/extras/")
    assert response.status_code == 303 and response["Location"] == SALE


def test_a_choice_made_in_the_dialog_closes_it(client, staff, stocked):
    client.force_login(staff)
    data = {"op": "add", "v": str(stocked.pk), "coupon": "", "from_dialog": "1"}
    assert client.post(QUOTE, data)["HX-Trigger"] == "peModalClose"
    assert "HX-Trigger" not in client.post(QUOTE, {"op": "add", "v": str(stocked.pk)})


def test_customer_search_is_403_without_a_fresh_password(client, owner):
    client.force_login(owner)
    wall(client)
    assert client.get("/portal/counter-sale/customers/", {"q": "a"}).status_code == 403


def test_a_sale_with_a_customer_and_no_fresh_password_records_nothing(client, owner, stocked):
    buyer = make_customer()
    client.force_login(owner)
    wall(client)
    response = client.post(SALE, sale_post(stocked, customer=str(buyer.pk)))
    assert response.status_code == 422
    assert "needs your password" in "".join(messages_of(response))
    assert not Order.objects.exists()
    assert "account_authentication_methods" in client.session  # and no POST was stored
    assert "account_reauthentication_state" not in client.session


def test_staff_quote_has_no_customer_results_target(client, staff, stocked):
    client.force_login(staff)
    body = client.post(QUOTE, {"op": "add", "v": str(stocked.pk)}).content.decode()
    assert 'id="sale-total"' in body
    assert "cust-results" not in body


def test_owner_quote_sends_no_results_target(client, owner, stocked):
    """The customer search lives in the dialog, which closes after a pick: the quote no longer
    sends an out-of-band swap for it (bug P8-1 cannot come back)."""
    client.force_login(owner)
    reauth(client)
    assert (
        "cust-results"
        not in client.post(QUOTE, {"op": "add", "v": str(stocked.pk)}).content.decode()
    )


# --- the replayed sale key with another ticket -------------------------------------------------
def test_replay_with_a_changed_ticket_says_the_sale_was_already_done(client, staff, stocked):
    client.force_login(staff)
    first = sale_post(stocked, qty=1)
    done = client.post(SALE, first)
    assert done.status_code == 303 and "replay" not in done["Location"]
    other = sale_post(stocked, qty=2, sale_key=first["sale_key"])
    replay = client.post(SALE, other)
    assert replay.status_code == 303 and replay["Location"].endswith("?replay=1")
    html = client.get(replay["Location"]).content.decode()
    order = Order.objects.get()
    assert f"This sale was already completed as {order.number}." in html
    assert Order.objects.count() == 1


# --- deliveries ----------------------------------------------------------------------------------
def test_bulk_out_skips_an_order_with_an_open_cancel_request(client, owner, staff, stocked):
    from apps.shop.models import CapKind, CapZone

    for kind in (CapKind.EXPRESS, CapKind.COD):
        CapZone.objects.get_or_create(kind=kind, cap="50100")
    free = confirmed_c_express(owner, staff, stocked)
    asked = confirmed_c_express(owner, staff, stocked)
    request_cancellation(order_id=asked.pk, customer=asked.user, reason="changed my mind")
    client.force_login(staff)
    page = client.get(reverse("portal:deliveries")).content.decode()
    assert "The customer asked to cancel this order." in page
    assert f'value="{asked.number}" aria-label' not in page
    response = client.post(
        reverse("portal:deliveries_out"), {"order[]": [free.number, asked.number]}
    )
    assert response.status_code == 303
    shown = messages_of(client.get(response["Location"]))
    assert "1 done, 1 refused." in shown
    assert any(asked.number in m and "asked to cancel" in m for m in shown)
    assert Order.objects.get(pk=asked.pk).status == "confirmed"
    assert Order.objects.get(pk=free.pk).status == "shipped"


def test_the_password_typed_in_the_dialog_opens_the_search(client, owner):
    client.force_login(owner)
    wall(client)
    answer = client.post(LINK, {"password_step": "1", "password": "x" * 4}, HTTP_HX_REQUEST="true")
    assert answer.status_code == 422  # a wrong password stays in the dialog (never 405)
