# ruff: noqa: F811, RUF001  (`anon` is an imported fixture; the page texts use minus and times signs)
"""Offers on the storefront in a real browser (plan-010 OF-E).

1. Home strip and menu link (with the dot) lead to the shop's offer view with the banner; the
   cards carry the -25 % badge and the struck normal price (390 / 360 / 1280 px, no horizontal
   scroll, taps >= 44 px, no console errors).
2. The product page shows the offer price and the "Only N at this price" note.
3. 7 units of the 5-unit offer variant: the cart and the checkout summary split the line
   (5 x EUR 15.00 offer + 2 x EUR 20.00 normal) with the note, and their totals are equal.
4. The offer ends (service call against the e2e database): placing the order shows "L'offerta e
   terminata" (IT) / "The offer has ended" (EN); the home strip is gone.

Seed: `offer_seed.seed_offers()` (ACTIVE zz-winter: ZZ Winter Rosa 20.00 and ZZ Winter Vaso 10.00,
-25 %, offer qty 5 each). The end tests re-seed first and the module re-seeds at the end.
Run with `-m mobile` against the e2e server.
"""

import re
from pathlib import Path
from typing import Any

import pytest
from offer_seed import end_offer, seed_offers
from ops_seed import clear_rate_buckets
from playwright.sync_api import Page, expect
from test_mobile_layout import WIDTHS
from test_storefront_ui import (  # noqa: F401 (anon is a fixture)
    PHONE,
    anon,
    assert_clean,
    dismiss_cookie_bar,
    goto,
    shot,
)

pytestmark = pytest.mark.mobile

MONEY = re.compile(r"€\s?([\d,]+\.\d{2})")
WIDTHS_OFFER = [360, 390, 1280]


@pytest.fixture(scope="module")
def seeded():
    data = seed_offers()
    yield data
    seed_offers()  # leave an ACTIVE winter offer behind after the end-of-offer tests


@pytest.fixture(autouse=True)
def _fresh_buckets(seeded):
    clear_rate_buckets()


def add_to_cart(page: Page, base: str, slug_path: str, qty: int) -> None:
    page.goto(f"{base}{slug_path}", wait_until="networkidle")
    dismiss_cookie_bar(page)
    variant = page.locator("input[name=variant_id]").first.input_value()
    token = page.locator("input[name=csrfmiddlewaretoken]").first.input_value()
    response = page.request.post(
        f"{base}/it/carrello/articoli/",
        form={"variant_id": variant, "qty": str(qty), "csrfmiddlewaretoken": token},
        headers={"Referer": page.url},
    )
    assert response.status in (200, 303), response.status


def money_of(text: str) -> float:
    found = MONEY.search(text)
    assert found, f"no amount in {text!r}"
    return float(found.group(1).replace(",", ""))


def open_checkout(page: Page, base: str) -> None:
    page.goto(f"{base}/it/cassa/", wait_until="networkidle")
    dismiss_cookie_bar(page)
    if page.locator("#co-form").count() == 0:
        pytest.skip("checkout is closed on this server (ORDERS_CHECKOUT_OPEN / dev preview off)")


# --- 1: strip, menu, banner, cards ---------------------------------------------------------------
@pytest.mark.parametrize("width", WIDTHS_OFFER)
def test_strip_menu_banner_and_cards(
    anon, e2e_base_url: str, screenshot_dir: Path, seeded, width: int
):
    page = anon(width)
    goto(page, e2e_base_url, "/it/")
    strip = page.locator(".ostrip")
    expect(strip).to_have_count(1)
    expect(strip).to_contain_text("Inverno ZZ")
    expect(strip).to_contain_text("fino a −25%")
    expect(strip).to_contain_text("Scopri")
    dot = page.locator(".nav-offers .odot")
    assert dot.count() >= 1, "the menu link with the dot is missing"
    assert_clean(page, screenshot_dir, f"offer-home-{width}", width=width)

    if width >= 1024:  # the desktop menu link
        page.locator(".nav-offers:visible").first.click()
    else:
        strip.click()
    page.wait_for_url(re.compile(r"/it/negozio/\?.*offer=zz-winter"))
    page.wait_for_load_state("networkidle")
    banner = page.locator(".obanner")
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("Inverno ZZ")
    expect(banner).to_contain_text("Offerta")
    expect(banner).to_contain_text("fino a −25%")
    expect(banner).to_contain_text("Termina il")
    cards = page.locator("#shop-grid .pc")
    expect(cards).to_have_count(2)
    expect(cards.first.locator(".pc-flag.offer")).to_have_text("-25%")
    expect(cards.first.locator(".price.offer s")).to_be_visible()
    rose = cards.filter(has_text="ZZ Winter Rosa")
    expect(rose.locator(".price.offer")).to_contain_text("€15.00")
    expect(rose.locator(".price.offer s")).to_have_text("€20.00")
    assert_clean(page, screenshot_dir, f"offer-shop-{width}", width=width)


def test_shop_offer_view_in_english(anon, e2e_base_url: str, seeded):
    page = anon(PHONE)
    goto(page, e2e_base_url, "/en/shop/?offer=zz-winter")
    banner = page.locator(".obanner")
    expect(banner).to_contain_text("ZZ Winter")
    expect(banner).to_contain_text("Offer")
    expect(banner).to_contain_text("up to −25%")
    expect(banner).to_contain_text("Ends on")
    assert page.errors == [], page.errors


# --- 2: the product page -------------------------------------------------------------------------
@pytest.mark.parametrize("width", WIDTHS_OFFER)
def test_product_page_shows_the_offer_price(
    anon, e2e_base_url: str, screenshot_dir: Path, seeded, width: int
):
    page = anon(width)
    rose: dict[str, Any] = seeded["rose"]
    goto(page, e2e_base_url, f"/it/prodotto/{rose['slug_it']}/")
    info = page.locator("main")
    expect(info).to_contain_text("€15.00")
    expect(info).to_contain_text("€20.00")  # the struck normal price
    expect(page.locator("[data-badge].offer")).to_have_text("−25%")
    expect(page.locator("[data-offer-note]")).to_be_visible()
    expect(page.locator("[data-offer-note]")).to_contain_text("Solo 5 a questo prezzo")
    assert_clean(page, screenshot_dir, f"offer-pdp-{width}", width=width)


# --- 3: cart and checkout split ------------------------------------------------------------------
@pytest.mark.parametrize("width", WIDTHS_OFFER)
def test_cart_and_checkout_split_the_line(
    anon, e2e_base_url: str, screenshot_dir: Path, seeded, width: int
):
    page = anon(width)
    base = e2e_base_url
    add_to_cart(page, base, f"/it/prodotto/{seeded['rose']['slug_it']}/", 7)
    page.goto(f"{base}/it/carrello/", wait_until="networkidle")
    dismiss_cookie_bar(page)
    parts = page.locator(".cart-page .cl-parts li")
    expect(parts).to_have_count(2)
    expect(parts.nth(0)).to_contain_text("5 ×")
    expect(parts.nth(0)).to_contain_text("€15.00")
    expect(parts.nth(0).locator(".otag")).to_have_text("Offerta")
    expect(parts.nth(1)).to_contain_text("2 ×")
    expect(parts.nth(1)).to_contain_text("€20.00")
    expect(page.locator(".cart-page .cl-note")).to_contain_text("Il prezzo in offerta vale per 5")
    line_total = money_of(page.locator(".cart-page .cl-total").first.inner_text())
    assert line_total == 115.00, line_total  # 5 x 15 + 2 x 20
    cart_subtotal = money_of(page.locator(".cart-page-sum .sum.tot").first.inner_text())
    assert cart_subtotal == 115.00, cart_subtotal
    assert_clean(page, screenshot_dir, f"offer-cart-{width}", width=width)

    open_checkout(page, base)
    summary = page.locator("#co-summary")
    expect(summary.locator(".cl-part")).to_have_count(2)
    expect(summary.locator(".cl-part").nth(0)).to_contain_text("5 ×")
    expect(summary.locator(".cl-part").nth(0)).to_contain_text("€15.00")
    expect(summary.locator(".cl-part").nth(1)).to_contain_text("2 ×")
    expect(summary.locator(".cl-part").nth(1)).to_contain_text("€20.00")
    expect(summary.locator(".cl-note")).to_contain_text("Il prezzo in offerta vale per 5")
    co_line = money_of(summary.locator(".co-lines li > b").first.inner_text())
    co_subtotal = money_of(summary.locator(".co-totals div", has_text="Subtotale").inner_text())
    assert co_line == line_total and co_subtotal == cart_subtotal, (co_line, co_subtotal)
    assert_clean(page, screenshot_dir, f"offer-checkout-{width}", width=width)


# --- 4: the offer ends while the customer is on the checkout --------------------------------------
def _fill_checkout(page: Page) -> None:
    page.fill("#id_email", "e2e-buyer@example.it")
    page.fill("#id_name", "Mario Rossi")
    page.fill("#id_street", "Via Roma 1")
    page.fill("#id_cap", "50100")
    page.wait_for_load_state("networkidle")
    page.fill("#id_city", "Firenze")
    page.fill("#id_province", "FI")
    page.locator("#id_accept_terms").check()


@pytest.mark.parametrize(
    ("lang", "cart_path", "checkout_path", "message"),
    [
        ("it", "/it/prodotto/{slug}/", "/it/cassa/", "L'offerta è terminata"),
        ("en", "/en/product/{slug}/", "/en/checkout/", "The offer has ended"),
    ],
)
def test_zz_offer_ends_before_the_order_is_placed(
    anon, e2e_base_url: str, screenshot_dir: Path, lang, cart_path, checkout_path, message
):
    data = seed_offers()  # a fresh ACTIVE winter offer (the previous run may have ended it)
    clear_rate_buckets()
    page = anon(PHONE)
    base = e2e_base_url
    rose = data["rose"]
    slug = rose["slug_it"] if lang == "it" else rose["slug_en"]
    page.goto(f"{base}{cart_path.format(slug=slug)}", wait_until="networkidle")
    dismiss_cookie_bar(page)
    variant = page.locator("input[name=variant_id]").first.input_value()
    token = page.locator("input[name=csrfmiddlewaretoken]").first.input_value()
    cart_url = "/it/carrello/articoli/" if lang == "it" else "/en/cart/items/"
    response = page.request.post(
        f"{base}{cart_url}",
        form={"variant_id": variant, "qty": "7", "csrfmiddlewaretoken": token},
        headers={"Referer": page.url},
    )
    assert response.status in (200, 303), response.status
    open_checkout(page, base) if lang == "it" else page.goto(
        f"{base}{checkout_path}", wait_until="networkidle"
    )
    dismiss_cookie_bar(page)
    if page.locator("#co-form").count() == 0:
        pytest.skip("checkout is closed on this server")
    expect(page.locator("#co-summary .cl-part")).to_have_count(2)
    _fill_checkout(page)

    end_offer(data["winter_id"])  # the offer ends while the page is open

    with page.expect_navigation():
        page.locator("#co-submit").click()
    page.wait_for_load_state("networkidle")
    body = page.locator("main")
    expect(body).to_contain_text(message)
    assert "/cassa/fatto/" not in page.url and "/checkout/done/" not in page.url, page.url
    # the page is re-priced: one normal-price line, no offer parts
    expect(page.locator("#co-summary .cl-part.on-offer")).to_have_count(0)
    shot(page, screenshot_dir, f"offer-ended-checkout-{lang}")

    # the home strip is hidden once the offer is over
    goto(page, base, f"/{lang}/")
    expect(page.locator(".ostrip")).to_have_count(0)
    shot(page, screenshot_dir, f"offer-ended-home-{lang}")
    assert tuple(WIDTHS)
