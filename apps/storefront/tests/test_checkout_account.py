# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-007 S2: checkout for customers (saved addresses, account email, option reasons)."""

import re

import pytest
from django.contrib.messages import get_messages
from django.test import override_settings

from apps.accounts.customer_services import ADDRESS_LIMIT
from apps.accounts.models import Address
from apps.orders.models import Order
from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.orders.tests.svc import make_customer
from apps.storefront.tests.test_checkout_views import (
    _env,
    cart_for,
    coverage,
    form_data,
    stocked,
    u,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


def default_address(user) -> Address:
    return Address.objects.get(user=user, is_default=True)


def saved_form(client, item, user, address, **over):
    """A POST that picks a saved address: the typed address fields are left empty."""
    blank = {"recipient": "", "street": "", "cap": "", "city": "", "province": ""}
    data = form_data(client, item, user=user, cap=address.cap)
    data.update(blank)
    data["saved_address"] = str(address.pk)
    data.update(over)
    return data


def test_t53_customer_page_prefills_account_data(client, stocked):
    user = make_customer()
    other = Address.objects.create(
        user=user,
        recipient_name="Luca",
        street="Via Dante 2",
        cap="20100",
        city="Milano",
        province="MI",
    )
    cart_for(client, stocked, user=user)
    page = client.get(u("checkout"))
    assert page.status_code == 200
    text = page.text
    assert re.search(rf'<input id="id_email"[^>]*readonly[^>]*value="{user.email}"', text)
    assert 'value="Maria Rossi"' in text and 'value="+39 333 1234567"' in text
    default = default_address(user)
    assert re.search(rf'id="id_saved_{default.pk}"[^>]*checked', text)
    assert not re.search(rf'id="id_saved_{other.pk}"[^>]*checked', text)
    assert "Use a new address" in text and "Save this address to my account" in text


def test_t54_saved_address_is_used_and_posted_email_ignored(client, stocked):
    user = make_customer()
    addr = default_address(user)
    cart_for(client, stocked, user=user)
    data = saved_form(client, stocked, user, addr, email="evil@example.test")
    r = client.post(u("checkout"), data)
    assert r.status_code == 303
    order = Order.objects.get()
    assert (order.addr_street, order.addr_cap, order.addr_city) == (
        addr.street,
        addr.cap,
        addr.city,
    )
    assert order.email == user.email


def test_t55_foreign_and_missing_saved_id_give_the_same_422(client, stocked):
    user = make_customer()
    stranger = make_customer()
    cart_for(client, stocked, user=user)
    results = []
    for pk in (default_address(stranger).pk, 99999999):
        data = saved_form(client, stocked, user, default_address(user), saved_address=str(pk))
        r = client.post(u("checkout"), data)
        assert r.status_code == 422
        results.append(list(r.context["form"].errors.get("saved_address", [])))
    assert results[0] == results[1] and results[0]
    assert Order.objects.count() == 0


def test_t56_save_address_after_placement_and_at_the_limit(client, stocked):
    user = make_customer()
    cart_for(client, stocked, user=user)
    data = form_data(client, stocked, user=user, street="Via Nuova 9", save_address="on")
    r = client.post(u("checkout"), data)
    assert r.status_code == 303
    assert Address.objects.filter(user=user, street="Via Nuova 9").count() == 1

    for i in range(ADDRESS_LIMIT):
        Address.objects.get_or_create(
            user=user,
            street=f"Via Pieno {i}",
            cap="50100",
            city="Firenze",
            province="FI",
            recipient_name="M",
        )
    cart_for(client, stocked, user=user)
    data = form_data(client, stocked, user=user, street="Via Ultima 1", save_address="on")
    r = client.post(u("checkout"), data)
    assert r.status_code == 303 and Order.objects.count() == 2
    assert not Address.objects.filter(user=user, street="Via Ultima 1").exists()
    assert any("not saved" in str(m) for m in get_messages(r.wsgi_request))


def test_t57_option_reasons(client, stocked):
    cart_for(client, stocked)
    guest = client.get(u("checkout"))
    cards = {o["code"]: o for o in guest.context["options"]}
    assert cards["B"]["link_url"].startswith(u("login") + "?next=")
    assert "Log in" in guest.text

    client.logout()
    incomplete = make_customer(registered=False)
    cart_for(client, stocked, user=incomplete)
    page = client.get(u("checkout"))
    cards = {o["code"]: o for o in page.context["options"]}
    assert cards["B"]["link_url"] == u("account_profile")
    assert cards["C"]["link_url"] == u("account_profile")
    assert "Complete your profile (mobile and an address)" in page.text

    client.logout()
    registered = make_customer()
    cart_for(client, stocked, user=registered)
    page = client.get(u("checkout"))
    cards = {o["code"]: o for o in page.context["options"]}
    # the normal rule reasons, no login / profile link
    assert not cards["C"]["enabled"] and cards["C"]["link_url"] == cards["B"]["link_url"] == ""
    assert "Complete your profile" not in page.text and "Log in to use" not in page.text
    assert "opens after your first completed order" in page.text


def test_t58_quote_uses_the_saved_address_cap(client, stocked):
    coverage("50100")
    user = make_customer()
    addr = default_address(user)
    cart_for(client, stocked, user=user)
    r = client.post(
        u("checkout_quote"),
        {"delivery_method": "express", "cap": "20100", "saved_address": str(addr.pk)},
    )
    assert r.context["cap"] == "50100"
    stranger = default_address(make_customer())
    foreign = client.post(
        u("checkout_quote"),
        {"delivery_method": "express", "cap": "50100", "saved_address": str(stranger.pk)},
    )
    missing = client.post(
        u("checkout_quote"),
        {"delivery_method": "express", "cap": "50100", "saved_address": "99999999"},
    )
    assert foreign.context["cap"] == "" == missing.context["cap"]
    assert foreign.context["shipping_note"] == missing.context["shipping_note"]


def test_t59_anonymous_page_has_no_customer_parts_and_banner_follows_the_flag(client, stocked):
    cart_for(client, stocked)
    page = client.get(u("checkout"))
    assert "Have an account?" in page.text
    assert 'name="saved_address"' not in page.text and "id_save_address" not in page.text
    assert "readonly" not in page.text.split('id="id_email"')[1][:120]
    with override_settings(CUSTOMER_ACCOUNTS_ENABLED=False):
        assert "Have an account?" not in client.get(u("checkout")).text
