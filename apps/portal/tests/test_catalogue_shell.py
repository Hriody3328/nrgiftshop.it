import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import resolve, reverse

BASE = Path(settings.BASE_DIR)
PC_RULE = re.compile(r"(^|[\s,}])\.(pc[\w-]*|price)\b", re.M)

URL_NAMES = {
    "product_list": {},
    "product_view_pref": {},
    "product_per_page_pref": {},
    "product_export": {},
    "product_new": {},
    "product_new_preview": {},
    "product_bulk": {},
    "product_bulk_price": {},
    "taxonomy_list": {},
    "product_preview": {"product_id": 1},
    "product_edit": {"product_id": 1},
    "product_active": {"product_id": 1},
    "product_duplicate": {"product_id": 1},
    "product_delete": {"product_id": 1},
    "product_history": {"product_id": 1},
    "product_prices": {"product_id": 1},
    "price_changes": {},
    "price_changes_doc": {},
    "price_changes_pdf": {},
    "price_changes_xlsx": {},
    "product_image_add": {"product_id": 1},
    "product_image_edit": {"product_id": 1, "image_id": 2},
    "product_image_delete": {"product_id": 1, "image_id": 2},
    "product_option_add": {"product_id": 1},
    "product_option_edit": {"product_id": 1, "option_id": 2},
    "product_option_delete": {"product_id": 1, "option_id": 2},
    "product_value_delete": {"product_id": 1, "option_id": 2, "value_id": 3},
    "product_variants_generate": {"product_id": 1},
    "product_variant_new": {"product_id": 1},
    "product_variant_edit": {"product_id": 1, "variant_id": 2},
    "product_variant_default": {"product_id": 1, "variant_id": 2},
    "product_variant_delete": {"product_id": 1, "variant_id": 2},
    "taxonomy_new": {"kind": "category"},
    "taxonomy_edit": {"kind": "category", "term_id": 1},
    "taxonomy_move": {"kind": "category", "term_id": 1},
    "taxonomy_delete": {"kind": "category", "term_id": 1},
}


@pytest.mark.parametrize("name", URL_NAMES)
def test_url_names_resolve_to_function_named_like_the_url(name):
    match = resolve(reverse(f"portal:{name}", kwargs=URL_NAMES[name]))
    assert match.url_name == name
    assert match.func.__name__ == name


def test_specific_product_routes_win_over_id_route():
    assert resolve("/portal/products/export.xlsx").url_name == "product_export"
    assert resolve("/portal/products/bulk/").url_name == "product_bulk"
    assert resolve("/portal/products/view/").url_name == "product_view_pref"
    assert resolve("/portal/products/new/").url_name == "product_new"
    assert resolve("/portal/products/7/").url_name == "product_edit"


# T25
@pytest.mark.django_db
def test_menu_links_point_to_real_pages_and_categories_are_owner_only(client, make_user):
    client.force_login(make_user("owner@example.it", "owner"))
    html = client.get("/portal/").content.decode()
    assert 'href="/portal/products/"' in html
    assert 'href="/portal/categories/"' in html
    assert 'href="/portal/products/new/"' in html

    client.force_login(make_user("staff@example.it", "staff"))
    html = client.get("/portal/").content.decode()
    assert 'href="/portal/products/"' in html
    assert 'href="/portal/products/new/"' in html
    assert 'href="/portal/categories/"' not in html
    assert client.get("/portal/categories/").status_code == 403


@pytest.mark.django_db
def test_stub_views_need_a_portal_role(client, make_user):
    assert client.get("/portal/products/").status_code == 302
    client.force_login(make_user("customer@example.it", "customer"))
    assert client.get("/portal/products/").status_code == 403


# T30
def test_card_css_lives_only_in_cards_css():
    cards = (BASE / "static/storefront/css/cards.css").read_text(encoding="utf-8")
    style = (BASE / "static/storefront/css/style.css").read_text(encoding="utf-8")
    assert ".pc-media" in cards
    assert ".price.sale" in cards
    for line in style.splitlines():
        selector = line.split("{")[0]
        if ".pc-add" in selector:
            continue  # the 640 px override stays in style.css
        assert not PC_RULE.search(selector), line


def test_storefront_base_links_cards_css_before_style_css():
    html = (BASE / "templates/storefront/base.html").read_text(encoding="utf-8")
    assert html.index("storefront/css/cards.css") < html.index("storefront/css/style.css")


def test_portal_base_links_cards_css_and_swaps_409_422():
    html = (BASE / "templates/portal/base.html").read_text(encoding="utf-8")
    assert "storefront/css/cards.css" in html
    assert "portal/catalogue.js" in html
    assert '"responseHandling"' in html
    assert '"code":"409|422","swap":true' in html
