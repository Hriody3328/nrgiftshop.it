# ruff: noqa: F401, F811, RUF001  (fixtures imported from the orders tests)
"""Fix round 1 part B (plan-007): L3 PIN, F3 JS, F4 receipt credits, F7 extras, F10 message,
unicode digits, F9 shared constant."""

from decimal import Decimal
from pathlib import Path
from unittest import mock

import pytest
from django.contrib.messages import get_messages
from django.test import override_settings

from apps.accounts.customer_services import ADDRESS_LIMIT
from apps.orders.models import Order
from apps.orders.services import ledger, lifecycle
from apps.orders.tests.conftest import category, make_product, owner, shop_ready, staff
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import make_customer, paypal_in, place, stock_up
from apps.storefront.tests.account_helpers import _account_env, u
from apps.storefront.tests.test_checkout_views import cart_for, form_data, stocked

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def item(owner, make_product):
    variant = make_product("Rosa").variants.get()
    stock_up(owner, variant, 50)
    return variant


# --- L3 ----------------------------------------------------------------------------------------
def test_l3_linked_guest_order_shows_no_pin_on_the_account_link_but_does_with_the_grant(
    client, item
):
    mine = make_customer()
    placed = place((item, 1), delivery="pickup", user=mine)
    order = placed.order
    client.force_login(mine)
    assert "Pickup code" in client.get(u("order", order.number)).text  # placed while logged in
    Order.objects.filter(pk=order.pk).update(placed_while_logged_in=False)
    assert "Pickup code" not in client.get(u("order", order.number)).text
    client.get(u("order", order.number) + f"?t={placed.raw_token}")  # the email link
    assert "Pickup code" in client.get(u("order", order.number)).text


# --- F3 ----------------------------------------------------------------------------------------
def test_f3_checkout_js_disables_the_hidden_manual_fields():
    js = (Path(__file__).resolve().parents[3] / "static/storefront/js/checkout.js").read_text(
        encoding="utf-8"
    )
    assert "el.disabled = off" in js and "co-manual" in js


# --- F4 ----------------------------------------------------------------------------------------
def test_f4_receipt_shows_credits_only_when_there_are_some(client, item, owner, staff):
    mine = make_customer(verified=True)
    order = place((item, 2), option="C", delivery="pickup", user=mine).order
    lifecycle.confirm_c(order, actor=staff)
    client.force_login(mine)
    assert "Credits" not in client.get(u("order_receipt", order.number)).text
    ledger.record_credit(order, amount=Decimal("20"), reason="gift", **panel(order), actor=owner)
    html = client.get(u("order_receipt", order.number)).text
    assert "Credits" in html and "−" in html and "20" in html


# --- F7 ----------------------------------------------------------------------------------------
def test_f7_extras_hidden_when_accounts_are_off_or_viewer_is_not_a_customer(client, item, staff):
    mine = make_customer()
    order = place((item, 1), user=mine).order
    client.force_login(mine)
    assert "What you can do" in client.get(u("order", order.number)).text
    with override_settings(CUSTOMER_ACCOUNTS_ENABLED=False):
        assert "What you can do" not in client.get(u("order", order.number)).text
    own = place((item, 1), user=staff, ip="x", session="x").order
    client.force_login(staff)
    r = client.get(u("order", own.number))
    assert r.status_code == 200 and "What you can do" not in r.text


# --- F10 ---------------------------------------------------------------------------------------
def test_f10_generic_message_when_the_limit_is_not_the_reason(client, stocked):
    user = make_customer()
    cart_for(client, stocked, user=user)
    data = form_data(client, stocked, user=user, street="Via Nuova 9", save_address="on")
    with mock.patch("apps.storefront.views.checkout.save_checkout_address", return_value=False):
        r = client.post(u("checkout"), data)
    texts = [str(m) for m in get_messages(r.wsgi_request)]
    assert any("not saved to your account." in t for t in texts)
    assert not any("keep up to" in t for t in texts)


# --- unicode digits ----------------------------------------------------------------------------
def test_superscript_digits_are_a_404_not_a_500_on_my_orders(client):
    client.force_login(make_customer())
    assert client.get(u("account_orders") + "?page=²").status_code == 404


def test_superscript_saved_address_id_is_not_a_500(client, stocked):
    user = make_customer()
    cart_for(client, stocked, user=user)
    r = client.post(
        u("checkout_quote"),
        {"delivery_method": "express", "cap": "50100", "saved_address": "²"},
    )
    assert r.status_code == 200 and r.context["cap"] == ""


# --- F9 ----------------------------------------------------------------------------------------
def test_f9_one_erased_domain_constant():
    from apps.core.privacy import ERASED_DOMAIN
    from apps.notify import services as notify_services
    from apps.orders import emails
    from apps.orders.services import placement

    assert ERASED_DOMAIN == "@erased.invalid"
    assert emails.ERASED_DOMAIN is placement.ERASED_DOMAIN is notify_services.ERASED_DOMAIN
