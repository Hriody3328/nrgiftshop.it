# ruff: noqa: F811  (the `anon` fixture is imported from test_storefront_ui)
"""Discount code on the storefront in a real browser (plan-011 C3, ui-verifier flows 1-3).

1. `?coupon=` link: the URL loses the parameter, the banner shows the code, the cart drawer shows
   "CODE -EUR x", "Risparmi" includes it and the free-shipping bar uses the discounted subtotal.
2. Drawer: an expired code says "scaduto" and is cleared; a minimum-order code keeps its message
   and its place in the session.
3. Checkout: apply / remove refresh the totals and the fingerprint, the coupon form is the empty
   `#co-coupon` OUTSIDE `#co-form`, and Enter in the code field never POSTs `/checkout/`.

Needs the e2e server (cart on, checkout dev preview on) seeded with `seed_demo_catalogue` and
`seed_demo_stock`; the coupons are seeded by `coupon_seed.seed_coupons()`. Italian texts need the
plan-011 msgids merged (C5). Run with `-m mobile`; a second run in a row is fine (the seed clears
the rate buckets). Do not run it against a server whose cart rate limit is already used up.
"""

import re
from pathlib import Path

import pytest
from coupon_seed import seed_coupons
from playwright.sync_api import Page, expect
from test_checkout_ui import add_first_buyable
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

MONEY = re.compile(r"-?€\s?([\d,]+\.\d{2})")


@pytest.fixture(scope="module")
def codes() -> dict[str, str]:
    return seed_coupons()


@pytest.fixture(autouse=True)
def _fresh_buckets(codes):
    """Each test starts with empty apply limits (the seed clears them once per module only)."""
    seed_coupons()


def amount(text: str) -> float:
    found = MONEY.search(text)
    assert found, f"no amount in {text!r}"
    return float(found.group(1).replace(",", ""))


def open_drawer(page: Page) -> None:
    page.locator("#cart-link").click()
    expect(page.locator("#drawer")).to_have_class(re.compile(r"\bopen\b"))
    expect(page.locator("#drawer-inner .cl").first).to_be_visible()


def apply_in_drawer(page: Page, code: str) -> None:
    box = page.locator("#drawer-inner .coupon-add")
    if not box.evaluate("el => el.open"):
        box.locator("summary").click()
    page.locator("#coupon-code-d").fill(code)
    with page.expect_response(re.compile(r"/(carrello|cart)/(codice|coupon)/")):
        page.locator("#drawer-inner .coupon-form button[type=submit]").click()
    page.wait_for_load_state("networkidle")


# --- flow 1: the link, the banner, the drawer ---------------------------------------------------
@pytest.mark.parametrize("width", WIDTHS)
def test_link_banner_and_drawer_line(anon, e2e_base_url, screenshot_dir: Path, codes, width: int):
    page = anon(width)
    page.goto(f"{e2e_base_url}/it/negozio/?coupon={codes['ok'].lower()}", wait_until="networkidle")
    dismiss_cookie_bar(page)
    assert "coupon" not in page.url and page.url.rstrip("/").endswith("/it/negozio")
    banner = page.locator(".coupon-banner")
    expect(banner).to_contain_text(codes["ok"])
    add_first_buyable(page, e2e_base_url)
    goto(page, e2e_base_url, "/it/negozio/")
    open_drawer(page)
    line = page.locator("#drawer-inner .coupon-line--applied")
    expect(line).to_contain_text(codes["ok"])
    row = page.locator("#drawer-inner .cart-coupon")
    discount = amount(row.inner_text())
    assert discount > 0
    save = amount(page.locator("#drawer-inner .cart-save").first.inner_text())
    assert save >= discount  # "Risparmi" includes the coupon
    total = amount(page.locator("#drawer-inner .sum.tot").inner_text())
    bar = page.locator("#drawer-inner .cart-progress")
    if bar.count():  # the free-shipping bar compares the discounted subtotal
        assert abs(float(bar.get_attribute("value") or "0") - total) < 0.005
    assert_clean(page, screenshot_dir, f"coupon-drawer-{width}", width=width)


# --- flow 2: hard clears, soft keeps ------------------------------------------------------------
def test_expired_clears_and_minimum_keeps(anon, e2e_base_url, screenshot_dir: Path, codes):
    page = anon(PHONE)
    add_first_buyable(page, e2e_base_url)
    goto(page, e2e_base_url, "/it/negozio/")
    open_drawer(page)
    apply_in_drawer(page, codes["expired"].lower())
    msg = page.locator("#drawer-inner .coupon-line__msg")
    expect(msg).to_contain_text("scaduto")
    assert msg.get_attribute("role") == "alert"
    page.keyboard.press("Escape")
    open_drawer(page)
    expect(page.locator("#drawer-inner .coupon-line")).to_have_count(0)  # cleared (K24)

    apply_in_drawer(page, codes["minimum"].lower())
    expect(page.locator("#drawer-inner .coupon-line__msg")).to_contain_text(
        "per usare questo codice"
    )
    shot(page, screenshot_dir, "coupon-drawer-minimum-360")
    page.keyboard.press("Escape")
    open_drawer(page)
    expect(page.locator("#drawer-inner .coupon-line--error")).to_have_count(1)  # kept
    assert_clean(page, screenshot_dir, "coupon-drawer-soft-360", width=PHONE)


# --- flow 3: checkout ---------------------------------------------------------------------------
def open_checkout(page: Page, base: str) -> None:
    add_first_buyable(page, base)
    page.goto(f"{base}/it/cassa/", wait_until="networkidle")
    dismiss_cookie_bar(page)
    if page.locator("#co-form").count() == 0:
        pytest.skip("checkout is closed on this server (ORDERS_CHECKOUT_OPEN / dev preview off)")


def fingerprint(page: Page) -> str:
    """The signed quote payload without its timestamp (`signing.dumps` adds one per call)."""
    return page.locator("#id_quote_fingerprint").input_value().split(":")[0]


def order_total(page: Page) -> float:
    return amount(page.locator("#co-summary .co-totals .tot dd").inner_text())


@pytest.mark.parametrize("width", WIDTHS)
def test_checkout_apply_and_remove(anon, e2e_base_url, screenshot_dir: Path, codes, width: int):
    page = anon(width)
    open_checkout(page, e2e_base_url)
    html = page.content()
    assert html.index('id="co-coupon"') < html.index('id="co-form"')  # D3
    assert page.locator("#co-form #co-coupon").count() == 0  # not nested
    before_fp, before_total = fingerprint(page), order_total(page)

    page.locator("#co-summary .coupon-add summary").click()
    page.locator("#co-coupon-code").fill(codes["ok"].lower())
    with page.expect_response(re.compile(r"/(cassa|checkout)/(codice|coupon)/")):
        page.locator("#co-summary .coupon-form button[type=submit]").click()
    expect(page.locator("#co-summary .coupon-line--applied")).to_contain_text(codes["ok"])
    assert fingerprint(page) != before_fp
    assert order_total(page) < before_total  # totals refreshed on the final price
    assert_clean(page, screenshot_dir, f"coupon-checkout-{width}", width=width)

    with page.expect_response(re.compile(r"/(cassa|checkout)/(codice|coupon)/rimuovi|remove")):
        page.locator("#co-summary .coupon-x").click()
    expect(page.locator("#co-summary .coupon-line--applied")).to_have_count(0)
    assert fingerprint(page) == before_fp
    assert abs(order_total(page) - before_total) < 0.005


def watch_posts(page: Page) -> list[str]:
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    return posts


def never_the_order_post(posts: list[str]) -> bool:
    return not any(re.search(r"/(cassa|checkout)/?$", url.split("?")[0]) for url in posts)


def test_enter_in_the_code_field_never_posts_checkout(anon, e2e_base_url, codes):
    page = anon(PHONE)
    open_checkout(page, e2e_base_url)
    posts = watch_posts(page)
    page.locator("#co-summary .coupon-add summary").click()
    field = page.locator("#co-coupon-code")
    field.fill(codes["ok"].lower())
    with page.expect_response(re.compile(r"/(cassa|checkout)/(codice|coupon)/")):
        field.press("Enter")
    expect(page.locator("#co-summary .coupon-line--applied")).to_be_visible()
    assert page.url.rstrip("/").endswith("/cassa")
    assert any("codice" in url or "coupon" in url for url in posts)
    assert never_the_order_post(posts), posts


def test_enter_without_javascript_goes_to_the_coupon_route(anon, e2e_base_url, codes):
    page = anon(PHONE, js=False)
    add_first_buyable(page, e2e_base_url)
    page.goto(f"{e2e_base_url}/it/cassa/", wait_until="load")
    if page.locator("#co-form").count() == 0:
        pytest.skip("checkout is closed on this server")
    posts = watch_posts(page)
    page.locator("#co-summary .coupon-add summary").click()  # <details> works without JS
    page.locator("#co-coupon-code").fill(codes["ok"].lower())
    with page.expect_navigation():
        page.locator("#co-coupon-code").press("Enter")
    assert never_the_order_post(posts), posts
    assert any("codice" in url or "coupon" in url for url in posts)
    assert page.url.rstrip("/").endswith("/cassa")  # 303 back to the checkout
    expect(page.locator("#co-summary .coupon-line--applied")).to_contain_text(codes["ok"])
