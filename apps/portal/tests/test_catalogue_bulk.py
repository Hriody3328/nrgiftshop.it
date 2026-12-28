"""Bulk activate / deactivate and the owner-only two-step price change (plan-002 T06, T08, T14)."""

import re
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils.html import escape

from apps.audit.models import ActivityLog
from apps.catalogue.models import Variant
from apps.catalogue.services import bulk, prices
from apps.catalogue.services.prices import FROM_PRODUCT

from .catalogue_fixtures import *  # noqa: F403


def gt(text: str) -> str:
    """The portal is English only (2026-12-21): a portal string is its msgid."""
    return text


BULK = "portal:product_bulk"
PRICE = "portal:product_bulk_price"


def price_of(product) -> Decimal | None:
    return Variant.objects.get(product=product).price


def messages_of(client, response) -> str:
    html = client.get(response["Location"]).content.decode()
    # the messages are toasts now: <li class="p-toast success" data-toast>...</li>
    return " ".join(re.findall(r'<li class="[^"]*"[^>]*>(.*?)</li>', html, flags=re.S))


# --- activate / deactivate ----------------------------------------------


@pytest.mark.django_db
def test_bulk_activate_reports_done_and_skipped_with_reason(owner_client, make_product):
    ready = make_product("Pronto", photo=True)
    no_photo = make_product("Senza foto")
    response = owner_client.post(
        reverse(BULK),
        {"action": "activate", "ids": [ready.pk, no_photo.pk], "next": "/portal/products/?q=x"},
    )
    assert response.status_code == 302 and response["Location"] == "/portal/products/?q=x"
    text = messages_of(owner_client, response)
    assert "1 done" in text and "1 skipped" in text and "photo" in text
    ready.refresh_from_db()
    no_photo.refresh_from_db()
    assert ready.active and not no_photo.active
    assert ActivityLog.objects.filter(action="catalogue.product_activated").count() == 1


@pytest.mark.django_db
def test_bulk_deactivate_and_staff_may_use_it(staff_client, make_product):
    live = make_product("Online", active=True)
    response = staff_client.post(reverse(BULK), {"action": "deactivate", "ids": str(live.pk)})
    assert response.status_code == 302
    live.refresh_from_db()
    assert not live.active
    assert ActivityLog.objects.filter(action="catalogue.product_deactivated").exists()


@pytest.mark.django_db
def test_bulk_off_site_next_goes_to_the_list(owner_client, make_product):
    p = make_product("Rosa", photo=True)
    response = owner_client.post(
        reverse(BULK), {"action": "activate", "ids": [p.pk], "next": "https://evil.example/"}
    )
    assert response["Location"] == reverse("portal:product_list")


@pytest.mark.django_db
def test_bulk_rejects_bad_input(owner_client, fast_products):
    many = [p.pk for p in fast_products(201)]
    assert owner_client.post(reverse(BULK), {"action": "activate", "ids": many}).status_code == 400
    assert (
        owner_client.post(reverse(BULK), {"action": "activate", "ids": "1,abc"}).status_code == 400
    )
    assert owner_client.post(reverse(BULK), {"action": "explode", "ids": "1"}).status_code == 400
    assert owner_client.get(reverse(BULK)).status_code == 405
    empty = owner_client.post(reverse(BULK), {"action": "activate"})
    assert empty.status_code == 302  # "Select at least one product" flash, back to the list


@pytest.mark.django_db
def test_bulk_exactly_200_ids_is_accepted(owner_client, fast_products):
    ids = [p.pk for p in fast_products(200)]
    response = owner_client.post(reverse(BULK), {"action": "deactivate", "ids": ids})
    assert response.status_code == 302


# --- price change -------------------------------------------------------


def preview(client, products, **over):
    data = {"ids": ",".join(str(p.pk) for p in products), "mode": "set", "value": "20,00"}
    data.update(over)
    return client.post(reverse(PRICE), data)


def token_of(response) -> str:
    return re.search(r'name="token" value="([^"]+)"', response.content.decode()).group(1)


def confirm(client, products, response, **over):
    data = {
        "step": "confirm",
        "ids": ",".join(str(p.pk) for p in products),
        "mode": "set",
        "value": "20,00",
        "token": token_of(response),
    }
    data.update(over)
    return client.post(reverse(PRICE), data)


@pytest.mark.django_db
def test_bulk_price_is_owner_only(staff_client, make_product):
    p = make_product("Rosa")
    assert staff_client.get(reverse(PRICE), {"ids": p.pk}).status_code == 403
    assert preview(staff_client, [p]).status_code == 403
    assert price_of(p) == Decimal("10.00")


@pytest.mark.django_db
def test_bulk_price_form_needs_ids(owner_client, make_product):
    p = make_product("Rosa")
    assert owner_client.get(reverse(PRICE)).status_code == 302
    page = owner_client.get(reverse(PRICE), {"ids": p.pk})
    assert page.status_code == 200 and 'name="value"' in page.content.decode()


@pytest.mark.django_db
def test_preview_then_confirm_changes_prices_and_logs(owner_client, make_product):
    a, b = make_product("A", price=Decimal("10.00")), make_product("B", price=Decimal("30.00"))
    response = preview(owner_client, [a, b], mode="pct", value="10")
    assert response.status_code == 200
    html = response.content.decode()
    assert "€11.00" in html and "€33.00" in html
    assert price_of(a) == Decimal("10.00")  # preview changes nothing
    done = confirm(owner_client, [a, b], response, mode="pct", value="10")
    assert done.status_code == 302
    assert (price_of(a), price_of(b)) == (Decimal("11.00"), Decimal("33.00"))
    log = ActivityLog.objects.filter(action="catalogue.price_changed", data__bulk=True)
    assert log.count() == 2
    first = log.filter(object_id=str(a.pk)).get().data
    assert (first["old"], first["new"]) == ("10.00", "11.00") and first["sku"]
    assert first["source"]["kind"] == "bulk"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("mode", "value", "expected"),
    [("set", "19.9950", "20.00"), ("pct", "-50", "5.00"), ("amount", "2,5", "12.50")],
)
def test_modes_round_half_up(owner_client, make_product, mode, value, expected):
    p = make_product("A", price=Decimal("10.00"))
    response = preview(owner_client, [p], mode=mode, value=value)
    confirm(owner_client, [p], response, mode=mode, value=value)
    assert price_of(p) == Decimal(expected)


@pytest.mark.django_db
def test_result_at_or_below_zero_is_422_and_nothing_changes(owner_client, make_product):
    p = make_product("A", price=Decimal("10.00"))
    response = preview(owner_client, [p], mode="amount", value="-10")
    assert response.status_code == 422
    assert escape(gt("The new price must be above zero.")) in response.content.decode()
    assert 'name="token"' not in response.content.decode()
    assert price_of(p) == Decimal("10.00")


@pytest.mark.django_db
def test_compare_at_conflict_is_422_unless_cleared(owner_client, owner, make_product):
    p = make_product("A", price=Decimal("10.00"))
    prices.set_variant_price(
        p.variants.get(), Decimal("10.00"), Decimal("15.00"), actor=owner, source=FROM_PRODUCT
    )
    assert preview(owner_client, [p], value="16,00").status_code == 422
    ok = preview(owner_client, [p], value="16,00", clear_compare_at="on")
    assert ok.status_code == 200
    confirm(owner_client, [p], ok, value="16,00", clear_compare_at="on")
    variant = p.variants.get()
    assert (variant.price, variant.compare_at_price) == (Decimal("16.00"), None)


@pytest.mark.django_db
def test_price_changed_after_preview_gives_new_preview_and_applies_nothing(
    owner_client, owner, make_product
):
    a, b = make_product("A"), make_product("B")
    response = preview(owner_client, [a, b])
    prices.set_variant_price(
        b.variants.get(), Decimal("11.00"), None, actor=owner, source=FROM_PRODUCT
    )
    result = confirm(owner_client, [a, b], response)
    assert result.status_code == 409
    html = result.content.decode()
    assert (
        escape(gt("Prices changed since the preview; preview again.")) in html
        and 'name="token"' in html
    )
    assert price_of(a) == Decimal("10.00")  # all or nothing


@pytest.mark.django_db
def test_expired_or_tampered_token_is_refused(owner_client, make_product, monkeypatch):
    p = make_product("A")
    response = preview(owner_client, [p])
    bad = confirm(owner_client, [p], response, token="not-a-token")
    assert bad.status_code == 409 and price_of(p) == Decimal("10.00")
    monkeypatch.setattr(bulk, "TOKEN_MAX_AGE", -1)
    expired = confirm(owner_client, [p], response)
    assert (
        expired.status_code == 409
        and escape(gt("The preview expired; preview again.")) in expired.content.decode()
    )
    assert price_of(p) == Decimal("10.00")


@pytest.mark.django_db
def test_bulk_price_rejects_too_many_ids(owner_client, fast_products):
    ids = ",".join(str(p.pk) for p in fast_products(201))
    assert owner_client.get(reverse(PRICE), {"ids": ids}).status_code == 400


@pytest.mark.django_db
def test_bulk_price_skips_unpriced_variants_in_percent_mode(owner_client, owner, category):
    from apps.catalogue.services import products

    p = products.create_product(actor=owner, category=category, name_it="Senza prezzo")
    response = preview(owner_client, [p], mode="pct", value="10")
    assert (
        response.status_code == 200
        and gt("Skipped, no price yet: %(skus)s").split(":")[0] in response.content.decode()
    )
