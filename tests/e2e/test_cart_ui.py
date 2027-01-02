# ruff: noqa: F811  (the `anon` fixture is imported from test_storefront_ui)
"""Cart drawer in a real browser (plan-005 B3): add to bag on a product page at 360 and 1280 px,
drawer opens, header badge shows 1, "+" stops at the cap, no horizontal scroll, no small tap
targets, no console errors. Needs the e2e server with STOREFRONT_CART_ENABLED (dev.py sets it)
and the seeded demo catalogue + stock (the product below must have free stock).
Run with `-m mobile`. The cart rate limit (60 / 10 min per session) is far above what this does.
"""

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect
from test_storefront_ui import DESKTOP, PHONE, anon, assert_clean, goto  # noqa: F401

pytestmark = pytest.mark.mobile

PRODUCT = "/it/prodotto/anello-solitario/"


def add_to_bag(page: Page, base: str) -> None:
    goto(page, base, PRODUCT)
    button = page.locator("[data-add-btn]")
    if button.is_disabled():
        pytest.skip("cart is off on the e2e server or the product is sold out")
    button.click()
    expect(page.locator("#drawer")).to_have_class(re.compile(r"\bopen\b"))


@pytest.mark.parametrize("width", [PHONE, DESKTOP])
def test_add_to_bag_opens_drawer_and_badge_shows_one(
    anon,
    e2e_base_url: str,
    screenshot_dir: Path,
    width: int,
) -> None:
    page = anon(width)
    add_to_bag(page, e2e_base_url)
    expect(page.locator("#cart-link [data-cart-count]")).to_have_text("1")
    assert page.locator("#drawer").get_attribute("aria-modal") == "true"
    assert page.locator("#drawer-inner .cl").count() == 1
    assert_clean(page, screenshot_dir, f"cart-drawer-{width}", width=width)


@pytest.mark.parametrize("width", [PHONE, DESKTOP])
def test_stepper_stops_at_max_and_drawer_closes(
    anon,
    e2e_base_url: str,
    screenshot_dir: Path,
    width: int,
) -> None:
    page = anon(width)
    add_to_bag(page, e2e_base_url)
    plus = page.locator("#drawer-inner .cl-qty button").last
    for _ in range(25):  # the cap is the free stock or the shop's per-line limit, at most 20
        if plus.is_disabled():
            break
        with page.expect_response(re.compile(r"/(carrello|cart)/(articoli|items)/")):
            plus.click()
        page.wait_for_load_state("networkidle")
        plus = page.locator("#drawer-inner .cl-qty button").last
    assert plus.is_disabled(), "the + button never reached its cap"
    shown = int(page.locator("#drawer-inner .cl-qty span").inner_text())
    expect(page.locator("#cart-link [data-cart-count]")).to_have_text(str(shown))
    assert_clean(page, screenshot_dir, f"cart-drawer-max-{width}", width=width)

    page.keyboard.press("Escape")
    expect(page.locator("#drawer")).not_to_have_class(re.compile(r"\bopen\b"))
    assert page.locator("#drawer").get_attribute("aria-hidden") == "true"
    assert "noscroll" not in (page.locator("body").get_attribute("class") or "")


def test_header_link_reopens_drawer_at_360(anon, e2e_base_url: str) -> None:
    page = anon(PHONE)
    add_to_bag(page, e2e_base_url)
    page.locator("#drawer [data-drawer-close]").first.click()
    expect(page.locator("#drawer")).not_to_have_class(re.compile(r"\bopen\b"))
    page.locator("#cart-link").click()
    expect(page.locator("#drawer")).to_have_class(re.compile(r"\bopen\b"))
    expect(page.locator("#drawer-inner .cl")).to_have_count(1)


def test_the_buy_bar_follows_the_visitor_and_a_double_tap_adds_one(
    anon,
    e2e_base_url: str,
    screenshot_dir: Path,
) -> None:
    page = anon(PHONE)
    goto(page, e2e_base_url, PRODUCT)
    button, bar = page.locator("[data-add-btn]"), page.locator("[data-buybar]")
    if button.is_disabled():
        pytest.skip("cart is off on the e2e server or the product is sold out")
    button.scroll_into_view_if_needed()
    expect(bar).to_be_hidden()
    page.evaluate("window.scrollTo(0, 0)")
    expect(bar).to_be_visible()
    # two taps in the same moment, before the answer of the first one
    page.locator("[data-bar-btn]").evaluate("b => { b.click(); b.click(); }")
    expect(page.locator("#drawer")).to_have_class(re.compile(r"\bopen\b"))
    page.wait_for_load_state("networkidle")
    expect(page.locator("#cart-link [data-cart-count]")).to_have_text("1")
    assert_clean(page, screenshot_dir, "buy-bar", width=PHONE)


def test_the_buy_bar_stays_on_phones_and_tablets(anon, e2e_base_url: str) -> None:
    page = anon(DESKTOP)
    goto(page, e2e_base_url, PRODUCT)
    expect(page.locator("[data-buybar]")).to_be_hidden()
