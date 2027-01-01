"""D0011 boosted navigation: the portal shell markup that lets pages change without a reload."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from .catalogue_fixtures import *  # noqa: F403

BOOSTED = {"HTTP_HX_REQUEST": "true", "HTTP_HX_BOOSTED": "true"}
TEMPLATES = Path(settings.BASE_DIR) / "templates" / "portal"
LISTS = (
    "stock/list.html",
    "purchases/list.html",
    "suppliers/list.html",
    "adjustments/list.html",
    "damaged/list.html",
    "coupons/list.html",
    "products/list.html",
)
DISINHERIT = 'hx-disinherit="hx-target hx-select hx-swap hx-indicator"'
IN_PLACE = (
    'hx-target="#p-results" hx-select="#p-results" '
    'hx-swap="outerHTML show:none" hx-indicator="#p-results"'
)


def body_tag(html):
    return re.search(r"<body\b[^>]*>", html).group(0)


@pytest.mark.django_db
def test_portal_pages_are_boosted_and_marked_as_the_portal_shell(owner_client):
    html = owner_client.get(reverse("portal:home")).content.decode()
    body = body_tag(html)
    assert 'hx-boost="true"' in body and 'data-shell="portal"' in body
    assert re.search(r'<main id="main" tabindex="-1"', html)
    assert '"historyRestoreAsHxRequest":false' in html
    head = html.split("</head>")[0]
    assert 'src="/static/shared/nav.js"' in head and 'href="/static/shared/nav.css"' in head
    # page scripts load once from <head>: a script inside a swapped body would never run
    assert "/static/portal/css/returns.css" in head
    for name in (
        "stock.js",
        "print.js",
        "portal.js",
        "catalogue.js",
        "combo.js",
        "back.js",
        "returns.js",
    ):
        assert f"/static/portal/{name}" in head or f"/static/portal/js/{name}" in head


@pytest.mark.django_db
def test_body_holds_no_page_scripts(owner_client):
    """Only the blocking sidebar loader sits in <body> (it restores the menu before first paint)."""
    for name in (
        "portal:home",
        "portal:purchase_new",
        "portal:adjustment_new",
        "portal:stock_list",
        "portal:return_list",
        "portal:return_new",
    ):
        html = owner_client.get(reverse(name)).content.decode()
        body = html.split("<body", 1)[1]
        scripts = re.findall(r"<script\b[^>]*>", body)
        assert scripts == ['<script src="/static/portal/sidebar.js">'], (name, scripts)


@pytest.mark.django_db
def test_login_page_is_another_shell_and_not_boosted(client):
    html = client.get(reverse("account_login")).content.decode()
    body = body_tag(html)
    assert 'hx-boost="true"' not in body
    assert 'data-shell="portal-auth"' in body


@pytest.mark.django_db
def test_logout_and_downloads_load_normally_and_there_is_no_language_form(
    owner_client, fast_products
):
    fast_products(3)
    html = owner_client.get(reverse("portal:home")).content.decode()
    for tag in re.findall(r"<a\b[^>]*account/logout[^>]*>", html):
        assert 'hx-boost="false"' in tag
    assert 'class="p-lang"' not in html and "/portal/language/" not in html  # English only
    products = owner_client.get(reverse("portal:product_list")).content.decode()
    exports = re.findall(r"<a\b[^>]*/portal/products/export\.xlsx[^>]*>", products)
    assert exports and all('hx-boost="false"' in a for a in exports)


def template(name):
    return (TEMPLATES / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", LISTS)
def test_list_rows_do_not_inherit_the_in_place_swap(name):
    """A row link inside #p-results opens its page (whole body); only the pager and the sort headers
    swap #p-results in place, and they say so themselves."""
    boxes = re.findall(r'<div id="p-results"[^>]*>', template(name))
    assert len(boxes) == 1 and DISINHERIT in boxes[0]


def test_pagers_and_sort_headers_name_their_in_place_swap():
    for name in ("stock/_pager.html", "products/_pager.html"):
        nav = re.search(r'<nav class="p-pager"[^>]*>', template(name)).group(0)
        assert 'hx-boost="true"' in nav and IN_PLACE in nav
    thead = re.search(r"<thead[^>]*>", template("products/list.html")).group(0)
    assert IN_PLACE in thead


def test_previews_shield_their_content():
    """Nothing in a live preview inherits its request (hx-include of the form) or the boost."""
    shielded = r'<div id="{}"[^>]*hx-disinherit="\*"'
    assert re.search(shielded.format("card-preview"), template("products/edit.html"))
    assert re.search(shielded.format("cp-preview"), template("coupons/form.html"))


@pytest.mark.django_db
def test_a_boosted_click_gets_the_whole_page(owner_client):
    """Views that send only rows to HTMX (orders, customers) send the whole page when boosted."""
    for name in ("portal:orders", "portal:customers"):
        plain = owner_client.get(reverse(name)).content.decode()
        boosted = owner_client.get(reverse(name), **BOOSTED)
        assert boosted.status_code == 200
        html = boosted.content.decode()
        assert "<html" in html and 'data-shell="portal"' in html
        assert html.count("<main") == plain.count("<main") == 1


@pytest.mark.django_db
def test_account_pages_are_their_own_shell_and_load_normally(owner_client):
    """Password and 2FA pages run their own scripts: never swapped in, never boosted."""
    html = owner_client.get(reverse("account_change_password")).content.decode()
    body = body_tag(html)
    assert 'hx-boost="true"' not in body
    assert 'data-shell="portal-account"' in body
    home = owner_client.get(reverse("portal:home")).content.decode()
    for name in ("account_change_password", "mfa_index"):
        links = re.findall(rf'<a href="{reverse(name)}"[^>]*>', home)
        assert links and all('hx-boost="false"' in a for a in links), name


def test_money_steps_are_plain_pages():
    """plan-008 R2 (no HTMX on gated forms): the money panel and the owner actions load and post
    normally; every link into them opts out of the boost. The order page opens the same forms in
    its dialog (owner 2026-12-29): `_dialog_link.html` carries that opt-out and the hx-get."""
    for name in ("orders/owner_action.html", "payments/order.html"):
        assert '{% block shell %} data-shell="portal-plain"{% endblock shell %}' in template(name)
    links = {
        "orders/_owner.html": 2,
        "orders/_request.html": 2,
        "payments/review.html": 1,
    }
    for name, count in links.items():
        tags = re.findall(r"<a\b[^>]*(?:money_url|a\.url|payments_order)[^>]*>", template(name))
        assert len(tags) == count, name
        # `_gate_link.html` (only the password in the dialog) is built on `_dialog_link.html`
        parts = ('hx-boost="false"', "partials/_dialog_link.html", "partials/_gate_link.html")
        assert all(any(part in t for part in parts) for t in tags), name
    assert "partials/_dialog_link.html" in template("partials/_gate_link.html")
    assert 'hx-boost="false"' in template("partials/_dialog_link.html")


def test_return_money_links_load_normally_and_the_order_find_keeps_to_itself():
    """plan-012 (D0011): every link or form into a money step of a return opts out of the boost,
    a drop page can take the plain shell, and Find's target is not inherited by other elements."""
    detail = template("returns/detail.html") + template("returns/_actions.html")
    tags = re.findall(r"<(?:a|form)\b[^>]*(?:refund_url|retry_url|drop_url)[^>]*>", detail)
    assert len(tags) == 3 and all('hx-boost="false"' in t for t in tags), tags
    assert 'data-shell="portal-plain"' in template("returns/reason.html")
    find = re.search(r'<form class="r-find"[^>]*>', template("returns/new.html")).group(0)
    assert "hx-disinherit=" in find and 'hx-sync="this:replace"' in find


@pytest.mark.django_db
def test_head_carries_the_referrer_and_asset_version(owner_client):
    html = owner_client.get(reverse("portal:home")).content.decode()
    head = html.split("</head>")[0]
    assert '<meta name="referrer" content="same-origin">' in head
    version = re.search(r'<meta name="asset-version" content="([0-9a-f]{12})">', head)
    assert version
    again = owner_client.get(reverse("portal:stock_list")).content.decode()
    assert f'<meta name="asset-version" content="{version.group(1)}">' in again
    body = body_tag(html)
    assert "data-nav-error=" in body and "{status}" in body and "data-nav-reload=" in body


@pytest.mark.django_db
def test_portal_scripts_and_styles_carry_a_version(owner_client, settings):
    """With the real storage every script / stylesheet URL has ?v=<digest>, so no browser runs an
    old sidebar.js after a change (Caddy caches /static/ as immutable)."""
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "config.storage.VersionedStaticFilesStorage"},
    }
    html = owner_client.get(reverse("portal:home")).content.decode()
    for name in ("shared/nav.js", "portal/sidebar.js", "portal/portal.js", "vendor/htmx.min.js"):
        assert re.search(rf'src="/static/{re.escape(name)}\?v=[0-9a-f]{{12}}"', html), name
    for name in ("shared/nav.css", "portal/portal.css"):
        assert re.search(rf'href="/static/{re.escape(name)}\?v=[0-9a-f]{{12}}"', html), name
    font = 'href="/static/storefront/fonts/inter-latin-400-normal.woff2"'
    assert font in html  # same URL as fonts.css uses
