"""plan-012 slice B in a real browser: a customer asks for a return of a delivered order, then sees
it on the order page. Also two storefront flows a unit test cannot see: "Add" on the wishlist page
and the language switch after the shop filters changed the address in place.

Seed first (e2e database): `tests/e2e/return_request_seed.py`. Run with `-m mobile`; needs
E2E_CUSTOMER_EMAIL / E2E_CUSTOMER_PASSWORD.
"""

import re

import pytest
from playwright.sync_api import Page, expect
from test_account_ui import _check
from test_mobile_layout import WIDTHS, _watch_console

pytestmark = pytest.mark.mobile


def _returnable_order(page: Page, base: str) -> str:
    """The path of the newest order that still offers a return."""
    page.goto(f"{base}/it/account/ordini/", wait_until="networkidle")
    links = page.locator("a[href*='/it/ordine/']")
    paths = {re.sub(r"\?.*$", "", str(a.get_attribute("href"))) for a in links.all()}
    for path in sorted(paths, reverse=True):
        page.goto(base + path, wait_until="networkidle")
        if page.locator("a[href$='/reso/']").count():
            return path
    pytest.skip("no delivered order to return (run return_request_seed.py)")


@pytest.mark.parametrize("width", WIDTHS)
def test_return_page_fits(make_customer_page, e2e_base_url: str, width: int) -> None:
    page = make_customer_page(width)
    path = _returnable_order(page, e2e_base_url)
    errors = _watch_console(page)
    _check(page, "order-returnable", width, errors)
    page.goto(f"{e2e_base_url}{path}reso/", wait_until="networkidle")
    _check(page, "return-request", width, errors)


def test_a_customer_asks_for_a_return(make_customer_page, e2e_base_url: str) -> None:
    page = make_customer_page(360)
    errors = _watch_console(page)
    path = _returnable_order(page, e2e_base_url)
    page.locator("a[href$='/reso/']").first.click()
    expect(page.locator("h1")).to_have_text("Restituisci articoli")
    page.locator(".ret-line select").first.select_option("1")
    page.locator("label[for='id_reason_changed_mind']").click()
    page.fill("#id_note", "Prova")
    page.locator(".ret-send").click()
    page.wait_for_url(f"**{path}")
    expect(page.locator(".ret-list li")).to_have_count(1)
    expect(page.locator(".ret-list")).to_contain_text("Richiesta ricevuta")
    assert not page.locator("a[href$='/reso/']").count()  # one open request at a time
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        _check(page, "order-with-return", width, errors)


def test_add_to_cart_from_the_wishlist(page: Page, e2e_base_url: str) -> None:
    page.goto(f"{e2e_base_url}/it/negozio/", wait_until="networkidle")
    card = page.locator(".pc", has=page.locator(".pc-add-btn")).first
    card.locator(".pc-fav").click()
    page.goto(f"{e2e_base_url}/it/preferiti/", wait_until="networkidle")
    with page.expect_response(lambda r: "carrello" in r.url and r.request.method == "POST") as got:
        page.locator("[data-wishlist] .pc-add-btn").first.click()
    assert got.value.status == 200
    assert page.url.endswith("/it/preferiti/")  # the button posts in place


def test_language_switch_keeps_the_filters(page: Page, e2e_base_url: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"{e2e_base_url}/it/negozio/", wait_until="networkidle")
    page.locator("select[name='sort']").first.select_option(index=1)
    page.wait_for_url("**sort=**")
    query = page.url.split("?")[1]
    with page.expect_navigation():
        page.locator(".lang button[value='en']").first.click()
    assert "/en/" in page.url and page.url.split("?")[1] == query
