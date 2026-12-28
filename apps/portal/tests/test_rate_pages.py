"""Rate analysis on the portal (plan-004 Build B, F10, F11): the stock card panel, the one-tap
price, the rate pill and the "Rate up" chip, the badge on purchase lines and the note after
saving. Everything with a cost or a rate change is owner-only (S2)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.messages import get_messages
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.catalogue.models import Product, Variant
from apps.shop.models import ShopSettings

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import age
from .test_purchase_pages import new_post

pytestmark = pytest.mark.django_db

LIST = "/portal/stock/"
OLD_COST, NEW_COST = "10.00", "12.00"  # +20 %: a jump; the price 25.00 -> suggested 30.00
UNIQUE = "13.97"  # a cost that appears nowhere else: it must never reach a staff page


def card(v) -> str:
    return f"/portal/stock/v/{v.pk}/"


def price_url(v) -> str:
    return f"/portal/stock/v/{v.pk}/price/"


def live(*variants):
    Product.objects.filter(variants__in=variants).update(active=True)
    Variant.objects.filter(pk__in=[v.pk for v in variants]).update(active=True, price="25.00")


def two_lots(owner, variant, receive, old=OLD_COST, new=NEW_COST):
    live(variant)
    today = timezone.localdate()
    receive(owner, (variant, 5, old), date=today - timedelta(days=3))
    return receive(owner, (variant, 4, new), date=today)


# ---- panel --------------------------------------------------------------------------------------


def test_panel_for_the_owner_has_old_vs_new_and_the_suggestion(
    owner_client, owner, variant, receive
):
    two_lots(owner, variant, receive)
    html = owner_client.get(card(variant)).content.decode()
    assert "Rate change" in html
    assert "€10.00" in html and "€12.00" in html
    assert "+20.0%" in html
    assert "60.0%" in html and "52.0%" in html  # margin 15/25 -> 13/25
    assert "€30.00" in html  # suggested price keeps the old margin
    assert (
        f'action="{price_url(variant)}"' in html and 'name="expected_price" value="25.00"' in html
    )
    assert "Set price" in html
    for label in ("Unit cost", "Selling price", "Profit per unit", "Margin", "Left in lot"):
        assert label in html


def test_staff_card_has_no_panel_cost_or_actions(staff_client, owner, variant, receive):
    two_lots(owner, variant, receive, new=UNIQUE)
    html = staff_client.get(card(variant)).content.decode()
    for text in ("Rate change", "Set price", UNIQUE, "€", "Adjust", "Mark damaged", "/price/"):
        assert text not in html, text


def test_not_comparable_when_the_iva_mode_changed(owner_client, owner, variant, receive):
    live(variant)
    today = timezone.localdate()
    ShopSettings.objects.update(purchase_rates_include_vat=True)
    receive(owner, (variant, 5, OLD_COST), date=today - timedelta(days=2))
    ShopSettings.objects.update(purchase_rates_include_vat=False)
    receive(owner, (variant, 5, NEW_COST), date=today, bill_total=Decimal("99.00"))
    html = owner_client.get(card(variant)).content.decode()
    assert "Different IVA mode: not comparable." in html
    assert "Set price" not in html


def test_single_lot_has_a_hint_and_no_table(owner_client, owner, variant, receive):
    live(variant)
    receive(owner, (variant, 5, OLD_COST))
    html = owner_client.get(card(variant)).content.decode()
    assert "Two purchases are needed to compare rates." in html
    assert "Set price" not in html


def test_no_price_points_to_the_product_page(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive)
    Variant.objects.filter(pk=variant.pk).update(price=None, active=False)
    html = owner_client.get(card(variant)).content.decode()
    assert "Set a price on the product page" in html and "Set price" not in html


def test_cheaper_lot_has_no_suggestion(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive, old="12.00", new="10.00")
    html = owner_client.get(card(variant)).content.decode()
    assert "Suggested price" not in html and "Set price" not in html


# ---- apply the price ----------------------------------------------------------------------------


def apply(client, variant, price="30.00", expected="25.00"):
    return client.post(price_url(variant), {"price": price, "expected_price": expected})


def test_apply_sets_the_price_and_logs_it(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive)
    response = apply(owner_client, variant)
    assert response.status_code == 302 and response["Location"] == card(variant)
    variant.refresh_from_db()
    assert variant.price == Decimal("30.00")
    row = ActivityLog.objects.get(action="catalogue.price_changed", data__new="30.00")
    assert row.data["source"]["kind"] == "stock_card"
    messages = [str(m) for m in get_messages(response.wsgi_request)]
    assert "Price updated." in messages


def test_apply_accepts_the_italian_decimal(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive)
    assert apply(owner_client, variant, price="31,50").status_code == 302
    variant.refresh_from_db()
    assert variant.price == Decimal("31.50")


def test_stale_price_is_409_with_a_message_and_nothing_changes(
    owner_client, owner, variant, receive
):
    two_lots(owner, variant, receive)
    Variant.objects.filter(pk=variant.pk).update(price="26.00")  # someone else changed it
    response = apply(owner_client, variant)
    assert response.status_code == 409
    html = response.content.decode()
    assert "The price changed since you opened this." in html
    assert "Reload the latest version" in html
    variant.refresh_from_db()
    assert variant.price == Decimal("26.00")


def test_compare_at_conflict_is_422_under_the_input(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive)
    Variant.objects.filter(pk=variant.pk).update(compare_at_price="28.00")
    response = apply(owner_client, variant, price="30.00")
    assert response.status_code == 422
    html = response.content.decode()
    assert "The old price is in the way: edit it on the product page." in html
    assert 'value="30.00"' in html  # the typed price stays
    variant.refresh_from_db()
    assert variant.price == Decimal("25.00")


@pytest.mark.parametrize("bad", ["", "abc", "0", "-5", "1,240", "10.505"])
def test_bad_prices_are_422(owner_client, owner, variant, receive, bad):
    two_lots(owner, variant, receive)
    response = apply(owner_client, variant, price=bad)
    assert response.status_code == 422, bad
    variant.refresh_from_db()
    assert variant.price == Decimal("25.00")


def test_bad_expected_price_is_422(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive)
    assert apply(owner_client, variant, expected="oops").status_code == 422


def test_apply_roles_and_methods(
    client, staff_client, customer_client, owner_client, owner, variant, receive
):
    two_lots(owner, variant, receive)
    assert apply(client, variant).status_code == 302  # anonymous: login
    assert apply(staff_client, variant).status_code == 403
    assert apply(customer_client, variant).status_code == 403
    assert owner_client.get(price_url(variant)).status_code == 405
    assert apply(owner_client, variant).status_code == 302
    assert owner_client.post("/portal/stock/v/999999/price/", {"price": "5.00"}).status_code == 404


# ---- stock list: pill and chip ------------------------------------------------------------------


def test_rate_pill_and_chip_for_the_owner(owner_client, owner, variant, variant2, receive):
    two_lots(owner, variant, receive)
    live(variant2)
    receive(owner, (variant2, 5, "5.00"))
    html = owner_client.get(LIST).content.decode()
    assert "rate ↑ 20.0%" in html
    assert "Rate up" in html and "show=rate_up" in html


def test_rate_up_filter_keeps_only_the_jumped_variants(
    owner_client, owner, variant, variant2, receive
):
    two_lots(owner, variant, receive)
    live(variant2)
    receive(owner, (variant2, 5, "5.00"))
    html = owner_client.get(LIST, {"show": "rate_up"}).content.decode()
    assert variant.sku in html and variant2.sku not in html


def test_staff_never_gets_the_pill_chip_or_filter(staff_client, owner, variant, variant2, receive):
    two_lots(owner, variant, receive, new=UNIQUE)
    live(variant2)
    receive(owner, (variant2, 5, "5.00"))
    plain = staff_client.get(LIST).content.decode()
    for text in ("rate ↑", "Rate up", "rate_up", "€", UNIQUE):
        assert text not in plain, text
    forced = staff_client.get(LIST, {"show": "rate_up", "sort": "-value"}).content.decode()
    # the owner-only params are dropped: both variants are listed, as in the default view
    assert variant.sku in forced and variant2.sku in forced
    assert "rate ↑" not in forced and "€" not in forced


# ---- purchase detail badge and the note after saving -------------------------------------------


def test_detail_badge_for_the_owner_only(
    owner_client, staff_client, owner, staff, variant, receive
):
    live(variant)
    today = timezone.localdate()
    receive(owner, (variant, 5, OLD_COST), date=today - timedelta(days=3))
    purchase = receive(staff, (variant, 4, NEW_COST), date=today)
    page = f"/portal/purchases/{purchase.pk}/"
    assert "+20.0% vs last lot" in owner_client.get(page).content.decode()
    mine = staff_client.get(page).content.decode()  # the author, inside 24 h: sees own rates
    assert "€12.00" in mine
    assert "vs last lot" not in mine and "rate up" not in mine
    age(purchase, 30)
    late = staff_client.get(page).content.decode()
    assert "€" not in late and "vs last lot" not in late


def test_no_badge_without_a_jump(owner_client, owner, variant, receive):
    live(variant)
    receive(owner, (variant, 5, OLD_COST), date=timezone.localdate() - timedelta(days=3))
    purchase = receive(owner, (variant, 4, "10.50"))
    assert (
        "vs last lot" not in owner_client.get(f"/portal/purchases/{purchase.pk}/").content.decode()
    )


def _messages(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


def test_note_after_saving_a_jump_is_for_the_owner_only(
    owner_client, staff_client, owner, variant, receive
):
    live(variant)
    receive(owner, (variant, 5, OLD_COST), date=timezone.localdate() - timedelta(days=3))
    by_staff = staff_client.post("/portal/purchases/new/", new_post([(variant, 2, NEW_COST)]))
    assert by_staff.status_code == 302
    assert not any("Rate up" in m or "12.00" in m for m in _messages(by_staff))
    by_owner = owner_client.post("/portal/purchases/new/", new_post([(variant, 2, "15.00")]))
    assert by_owner.status_code == 302
    notes = [m for m in _messages(by_owner) if "Rate up" in m]
    assert notes == ["Rate up on 1 product: check its selling price on the stock page."]
    assert not any("15.00" in m for m in _messages(by_owner))  # a count, never an amount


def test_no_note_without_a_jump(owner_client, owner, variant, receive):
    live(variant)
    receive(owner, (variant, 5, OLD_COST), date=timezone.localdate() - timedelta(days=3))
    response = owner_client.post("/portal/purchases/new/", new_post([(variant, 2, "10.20")]))
    assert not any("Rate up" in m for m in _messages(response))


# ---- strict templates, queries ------------------------------------------------------------------


@pytest.mark.usefixtures("strict_templates")
def test_owner_and_staff_pages_render_clean(
    owner_client, staff_client, owner, variant, variant2, receive
):
    purchase = two_lots(owner, variant, receive, new=UNIQUE)
    live(variant2)
    receive(owner, (variant2, 5, "5.00"))
    owner_pages = [card(variant), LIST, f"{LIST}?show=rate_up", f"/portal/purchases/{purchase.pk}/"]
    for path in owner_pages:
        assert "INVALID" not in owner_client.get(path).content.decode(), path
    stale = apply(owner_client, variant, expected="1.00")
    assert stale.status_code == 409 and "INVALID" not in stale.content.decode()
    for path in (card(variant), LIST, f"{LIST}?show=rate_up&sort=-value", f"{LIST}?page=2"):
        html = staff_client.get(path).content.decode()
        assert "INVALID" not in html and UNIQUE not in html and "€" not in html, path


def test_stock_list_queries_stay_flat_for_the_owner(owner_client, owner, make_product, receive):
    first = make_product("Uno").variants.get()
    two_lots(owner, first, receive)
    with CaptureQueriesContext(connection) as small:
        owner_client.get(LIST)
    many = [make_product(f"Item {i:02d}").variants.get() for i in range(10)]
    live(*many)
    receive(owner, *[(v, 1, "1.00") for v in many])
    with CaptureQueriesContext(connection) as big:
        owner_client.get(LIST)
    assert len(big) == len(small) <= 14


def test_card_query_cap_with_the_panel(
    owner_client, owner, variant, receive, django_assert_max_num_queries
):
    two_lots(owner, variant, receive)
    with django_assert_max_num_queries(20):
        assert owner_client.get(card(variant)).status_code == 200


# ---- fix round 1 --------------------------------------------------------------------------------


def test_expected_price_error_has_a_visible_message_once(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive)
    response = apply(owner_client, variant, expected="oops")
    html = response.content.decode()
    assert response.status_code == 422
    assert html.count('id="s-price-err"') == 1
    assert 'aria-describedby="s-price-err"' in html
    assert 'id="s-rates-alert"' not in html or html.count('id="s-rates-alert"') == 1


def test_applying_the_same_price_says_nothing_changed(owner_client, owner, variant, receive):
    two_lots(owner, variant, receive)
    logged = ActivityLog.objects.filter(action="catalogue.price_changed").count()
    response = apply(owner_client, variant, price="25.00", expected="25.00")
    assert response.status_code == 302
    messages = [str(m) for m in get_messages(response.wsgi_request)]
    assert messages == ["Nothing changed."]
    assert ActivityLog.objects.filter(action="catalogue.price_changed").count() == logged


def test_after_set_price_the_card_shows_the_note_and_no_new_suggestion(
    owner_client, owner, variant, receive
):
    two_lots(owner, variant, receive)
    assert apply(owner_client, variant).status_code == 302
    html = owner_client.get(card(variant)).content.decode()
    assert "Price updated on" in html
    assert "Suggested price" not in html and "Set price" not in html


def test_a_jump_that_a_later_cheaper_lot_replaced_shows_no_rate_up(
    owner_client, owner, variant, receive
):
    two_lots(owner, variant, receive)  # 10 -> 12
    receive(owner, (variant, 3, "9.00"), date=timezone.localdate())
    html = owner_client.get(LIST).content.decode()
    assert "rate ↑" not in html
    only = owner_client.get(LIST, {"show": "rate_up"}).content.decode()
    assert variant.sku not in only
