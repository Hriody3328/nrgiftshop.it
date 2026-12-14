"""Storefront in a real browser (plan-003 E2-E9): shop filters, show more, live search, product
variants, wishlist, language switch, contact form, and the no-JS fallbacks.

Needs the e2e server seeded with `seed_demo_catalogue --images=placeholder` and `seed_demo_stock`.
Run with `-m mobile`. Variant tests skip when no seeded product has two or more variants.

The contact rate limit counts per IP per hour (cache table): the rate-limit test is the last test
in this file. Clear the cache table (or wait an hour) before a second run, or the first contact
submit of the next run already sees the banner.
"""

import re
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect
from test_mobile_layout import CHECK_JS, MIN_TAP, WIDTHS, _watch_console, limits

pytestmark = pytest.mark.mobile

PHONE = 360
DESKTOP = 1280
HEIGHT = 800


# --- fixtures and helpers -------------------------------------------------------------------


@pytest.fixture
def anon(browser: Browser) -> Iterator:
    """Factory: an anonymous page at a width. Console errors are collected on `page.errors`."""
    contexts: list[BrowserContext] = []

    def _make(width: int, *, js: bool = True) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
            java_script_enabled=js,
        )
        contexts.append(context)
        page = context.new_page()
        page.errors = _watch_console(page)  # type: ignore[attr-defined]
        return page

    yield _make
    for context in contexts:
        context.close()


def _get(url: str) -> str:
    with urllib.request.urlopen(url, timeout=10) as resp:  # noqa: S310
        return resp.read().decode("utf-8")


@pytest.fixture(scope="session")
def variant_product(e2e_base_url: str) -> dict[str, str]:
    """A seeded public product with >= 2 variant chips: {'it': path, 'en': path}."""
    for page_no in (1, 2, 3):
        html = _get(f"{e2e_base_url}/it/negozio/?page={page_no}")
        for slug in dict.fromkeys(re.findall(r'href="(/it/prodotto/[^"/]+/)"', html)):
            body = _get(f"{e2e_base_url}{slug}")
            if len(re.findall(r"data-chip\b", body)) >= 2:
                en = re.search(r'hreflang="en" href="[^"]*?(/en/[^"]+)"', body)
                if en:
                    return {"it": slug, "en": en.group(1)}
    pytest.skip("no seeded product has two or more variants")


def shot(page: Page, shots: Path, name: str) -> str:
    path = shots / f"{name}.png"
    page.screenshot(path=str(path), full_page=True)
    return str(path)


def dismiss_cookie_bar(page: Page) -> None:
    reject = page.locator("#cookie [data-ck='0']")
    if reject.is_visible():
        reject.click()


def goto(page: Page, base: str, path: str, *, idle: bool = True) -> None:
    page.goto(f"{base}{path}", wait_until="networkidle" if idle else "load")
    dismiss_cookie_bar(page)


def assert_clean(page: Page, shots: Path, name: str, *, width: int) -> None:
    """No horizontal scroll, no tap target below 44 px, no console error."""
    problems = page.evaluate(CHECK_JS, limits(width, portal=False)) + page.errors
    assert not problems, f"{name} @ {width}px ({shot(page, shots, name)}):\n  " + "\n  ".join(
        problems
    )


def card_count(page: Page) -> int:
    return page.locator("#shop-grid .pc").count()


def count_from_text(text: str) -> int:
    return int(re.search(r"\d+", text).group())  # type: ignore[union-attr]


def tap_size(page: Page, selector: str) -> tuple[float, float]:
    box = page.locator(selector).first.bounding_box()
    assert box, f"{selector} has no box"
    return box["width"], box["height"]


# --- E1 (variants product): layout, same checks as test_mobile_layout -------------------------


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("lang", ["it", "en"])
def test_variant_product_layout(
    anon, e2e_base_url: str, screenshot_dir: Path, variant_product, lang: str, width: int
) -> None:
    page = anon(width)
    page.goto(f"{e2e_base_url}{variant_product[lang]}", wait_until="networkidle")
    assert_clean(page, screenshot_dir, f"variant-product-{lang}-{width}", width=width)


# --- E2 shop filter sheet at 360 ----------------------------------------------------------------


def test_shop_filter_sheet_at_360(anon, e2e_base_url: str, screenshot_dir: Path) -> None:
    page = anon(PHONE)
    goto(page, e2e_base_url, "/it/negozio/")
    total = count_from_text(page.locator("#shop-count").inner_text())
    page.evaluate("window.__noReload = true")

    page.locator("[data-open-filters]").click()
    side = page.locator("#shop-side")
    expect(side).to_have_class(re.compile(r"\bopen\b"))
    assert page.locator("[data-open-filters]").get_attribute("aria-expanded") == "true"

    page.locator("#shop-side label.fo:has(input[name=cat][value=box-regalo])").click()
    expect(page.locator("#shop-count")).not_to_have_text(re.compile(rf"^{total}\b"))
    filtered = count_from_text(page.locator("#shop-count").inner_text())
    assert 0 < filtered < total, (filtered, total)
    assert page.evaluate("window.__noReload === true"), "the filter reloaded the whole page"
    assert page.locator("#filter-badge").inner_text().strip("() \n") == "1"
    assert "cat=box-regalo" in page.url, page.url
    # the apply button shows the number of products in the result
    expect(page.locator("#show-label")).to_contain_text(str(filtered))
    assert page.evaluate("window.__noReload === true")

    page.locator("#show-btn").click()
    expect(side).not_to_have_class(re.compile(r"\bopen\b"))
    assert page.locator("[data-open-filters]").get_attribute("aria-expanded") == "false"
    assert card_count(page) == min(filtered, 30)

    page.reload(wait_until="networkidle")
    assert "cat=box-regalo" in page.url
    assert count_from_text(page.locator("#shop-count").inner_text()) == filtered
    page.locator("[data-open-filters]").click()
    assert page.locator("input[name=cat][value=box-regalo]").is_checked()
    assert page.locator("#filter-badge").inner_text().strip("() \n") == "1"
    assert not page.errors, page.errors  # type: ignore[attr-defined]


def test_shop_main_controls_have_tap_size(anon, e2e_base_url: str) -> None:
    page = anon(PHONE)
    goto(page, e2e_base_url, "/it/negozio/")
    for sel in ("[data-open-filters]", "#shop-sort", ".pc-fav", "a[data-more]", "#burger"):
        w, h = tap_size(page, sel)
        assert w >= MIN_TAP - 0.5 and h >= MIN_TAP - 0.5, f"{sel} is {w:.0f}x{h:.0f}"
    page.locator("[data-open-filters]").click()
    for sel in ("[data-close-filters]", "#show-btn", "#shop-side label.fo"):
        w, h = tap_size(page, sel)
        assert w >= MIN_TAP - 0.5 and h >= MIN_TAP - 0.5, f"{sel} is {w:.0f}x{h:.0f}"


# --- E3 show more, back and forward -----------------------------------------------------------


def test_show_more_appends_cards_and_history_works(anon, e2e_base_url: str) -> None:
    page = anon(PHONE)
    goto(page, e2e_base_url, "/it/negozio/")
    total = count_from_text(page.locator("#shop-count").inner_text())
    assert total > 30, "the seed must have more than one page of products"
    first = card_count(page)
    assert first == 30
    page.evaluate("window.__noReload = true")
    page.locator("a[data-more]").click()
    expect(page.locator("#shop-grid .pc")).to_have_count(min(total, 60))
    assert page.evaluate("window.__noReload === true"), "show more reloaded the page"
    assert "page=2" in page.url, page.url

    grown = card_count(page)
    href = page.locator("#shop-grid .pc a.pc-link").first.get_attribute("href")
    page.locator("#shop-grid .pc a.pc-link").first.click()
    page.wait_for_url(f"**{href}")
    page.go_back(wait_until="networkidle")
    assert "/negozio/" in page.url
    assert card_count(page) >= 30
    assert "page=2" in page.url, page.url  # the appended page is still addressable
    page.go_forward(wait_until="networkidle")
    assert page.url.endswith(href), page.url
    page.go_back(wait_until="networkidle")
    assert card_count(page) >= min(grown, 30)
    assert not page.errors, page.errors  # type: ignore[attr-defined]


# --- E4 live search ---------------------------------------------------------------------------


def test_live_search_rows_and_enter_goes_to_shop(
    anon, e2e_base_url: str, screenshot_dir: Path
) -> None:
    page = anon(DESKTOP)
    goto(page, e2e_base_url, "/it/")
    box = page.locator("form.hsearch input[name=q]")
    box.click()
    box.press_sequentially("cand", delay=60)
    rows = page.locator("#suggest-d a[role=option]")
    expect(rows.first).to_be_visible()
    n = rows.count()
    # up to 5 products plus the "see all results" row
    assert 2 <= n <= 6, f"{n} rows ({shot(page, screenshot_dir, 'live-search-1280')})"
    assert "q=cand" in (rows.last.get_attribute("href") or "")
    box.press("Enter")
    page.wait_for_url(re.compile(r"/it/negozio/\?.*q=cand"))
    assert count_from_text(page.locator("#shop-count").inner_text()) >= 1
    assert not page.errors, page.errors  # type: ignore[attr-defined]


# --- E5 product variants ----------------------------------------------------------------------


def test_variant_pick_changes_price_image_state_and_url(
    anon, e2e_base_url: str, screenshot_dir: Path, variant_product
) -> None:
    page = anon(PHONE)
    goto(page, e2e_base_url, variant_product["it"])
    chips = page.locator("a[data-chip]")
    assert chips.count() >= 2
    before_price = page.locator("[data-price]").inner_text()
    before_state = page.locator(".pdp-state").get_attribute("data-state")
    page.evaluate("window.__noReload = true")

    value = page.locator("a[data-chip]:not([aria-current]):not(.out)").first.get_attribute(
        "data-value"
    )
    other = page.locator(f"a[data-chip][data-value='{value}']")
    other.click()
    expect(page.locator("[data-price]")).not_to_have_text(before_price)
    assert "v=" in page.url, page.url
    assert other.get_attribute("aria-current") == "true"
    assert page.locator("[data-variant-input]").input_value() == page.url.split("v=")[1]
    assert page.evaluate("window.__noReload === true")
    assert page.locator(".pdp-state").get_attribute("data-state") in {"ok", "low"}

    # a chip that is sold out: the state changes and the buy button is disabled
    out = page.locator("a[data-chip].out")
    if out.count():
        out.first.click()
        expect(page.locator(".pdp-state")).to_have_attribute("data-state", "out")
        # with the cart off the button is always disabled; it must be disabled here either way
        assert page.locator("[data-add-btn]").is_disabled()
    else:
        pytest.fail(f"no sold-out chip to check ({shot(page, screenshot_dir, 'variant-noout')})")
    assert before_state == "ok"
    assert not page.errors, page.errors  # type: ignore[attr-defined]


def test_variant_pick_changes_main_image(anon, e2e_base_url: str, variant_product) -> None:
    page = anon(PHONE)
    goto(page, e2e_base_url, variant_product["it"])
    thumbs = page.locator("[data-thumb]")
    if thumbs.count() < 2:
        pytest.skip("the variants product has fewer than two photos")
    on_before = page.locator("[data-thumb].on").get_attribute("data-thumb")
    for chip in page.locator("a[data-chip]:not(.out)").all():
        chip.click()
        if page.locator("[data-thumb].on").get_attribute("data-thumb") != on_before:
            return
    pytest.fail("no variant moved the gallery to its own photo")


# --- E6 wishlist -------------------------------------------------------------------------------


def test_wishlist_heart_count_page_and_unheart(anon, e2e_base_url: str) -> None:
    page = anon(PHONE)
    goto(page, e2e_base_url, "/it/negozio/")
    count = page.locator("header [data-wish-count], .hicon [data-wish-count]").first
    heart = page.locator("#shop-grid .pc-fav").first
    name = page.locator("#shop-grid .pc a.pc-link").first.inner_text().strip()
    heart.click()
    assert heart.get_attribute("aria-pressed") == "true"
    expect(count).to_have_text("1")

    goto(page, e2e_base_url, "/it/preferiti/")
    cards = page.locator("[data-wishlist] .pc")
    expect(cards).to_have_count(1)
    assert name in cards.first.inner_text()
    expect(page.locator("[data-wishlist-empty]")).to_be_hidden()

    cards.first.locator(".pc-fav").click()
    expect(page.locator("[data-wishlist-empty]")).to_be_visible()
    expect(cards).to_have_count(0)
    assert not page.locator("[data-wishlist] .pc-fav").count()
    assert page.evaluate("(localStorage.getItem('nr-wish') || '[]')") in ("[]", "")
    assert not page.errors, page.errors  # type: ignore[attr-defined]


# --- E7 language switch ------------------------------------------------------------------------


def test_language_switch_on_product_uses_the_other_slug(
    anon, e2e_base_url: str, variant_product
) -> None:
    page = anon(DESKTOP)
    goto(page, e2e_base_url, variant_product["it"])
    assert variant_product["it"] != variant_product["en"].replace("/en/product/", "/it/prodotto/")
    page.locator("button[name=language][value=en]:visible").first.click()
    page.wait_for_url(f"**{variant_product['en']}")
    assert "/en/" in page.url
    page.locator("button[name=language][value=it]:visible").first.click()
    page.wait_for_url(f"**{variant_product['it']}")
    assert not page.errors, page.errors  # type: ignore[attr-defined]


# --- E9 JavaScript disabled -------------------------------------------------------------------


def test_nojs_shop_filter_via_apply(anon, e2e_base_url: str) -> None:
    page = anon(PHONE, js=False)
    page.goto(f"{e2e_base_url}/it/negozio/")
    page.locator("input[name=cat][value=box-regalo]").check(force=True)
    with page.expect_navigation():
        page.locator("#show-btn").click()
    assert "cat=box-regalo" in page.url, page.url
    assert page.locator("input[name=cat][value=box-regalo]").is_checked()
    assert 0 < card_count(page) < 53
    assert page.locator("a[data-more], .more-wrap a").count() <= 1  # a plain link


def test_nojs_product_chip_is_a_link(anon, e2e_base_url: str, variant_product) -> None:
    page = anon(PHONE, js=False)
    page.goto(f"{e2e_base_url}{variant_product['it']}")
    chip = page.locator("a[data-chip]:not([aria-current])").first
    href = chip.get_attribute("href")
    assert href and href.startswith("?v="), href
    with page.expect_navigation():
        chip.click()
    assert page.url.endswith(href), page.url
    assert page.locator("a[data-chip][aria-current]").count() == 1
    assert page.locator("a[data-chip][aria-current]").get_attribute("href") == href


def test_nojs_contact_form_submits(anon, e2e_base_url: str) -> None:
    page = anon(PHONE, js=False)
    page.goto(f"{e2e_base_url}/it/contatti/")
    page.wait_for_timeout(3300)  # the form has a time token: faster submits are dropped
    page.fill("#id_name", "Mario Rossi")
    page.fill("#id_email", "mario@example.it")
    page.fill("#id_message", "Vorrei un cesto regalo per un'azienda.")
    page.check("#id_privacy")
    with page.expect_navigation():
        page.locator("form.cform button[type=submit]").click()
    assert page.locator(".csent").is_visible(), page.url
    assert "sent=1" in page.url, page.url


# --- E8 contact form (last: it uses up the per-IP rate limit) ---------------------------------


def fill_and_send(page: Page, base: str, n: int) -> int:
    page.goto(f"{base}/it/contatti/", wait_until="networkidle")
    page.wait_for_timeout(3300)
    page.fill("#id_name", f"Test {n}")
    page.fill("#id_email", "test@example.it")
    page.fill("#id_message", f"Messaggio di prova numero {n}.")
    page.check("#id_privacy")
    with page.expect_response(lambda r: r.request.method == "POST") as info:
        page.locator("form.cform button[type=submit]").click()
    return info.value.status


def test_zz_contact_success_then_rate_limit_banner(
    anon, e2e_base_url: str, screenshot_dir: Path
) -> None:
    page = anon(PHONE)
    first = fill_and_send(page, e2e_base_url, 1)
    assert first in (200, 302), first
    page.wait_for_load_state("networkidle")
    if page.locator(".cform.csent").count() == 0:
        pytest.fail(
            f"no success state after a valid submit ({shot(page, screenshot_dir, 'contact')})"
        )
    expect(page.locator(".cform.csent")).to_be_visible()
    assert page.locator(".cform.csent").bounding_box()["width"] <= PHONE  # type: ignore[index]

    banner_status = None
    for n in range(2, 9):
        status = fill_and_send(page, e2e_base_url, n)
        if page.locator(".cbanner.err").count():
            banner_status = status
            break
    assert banner_status is not None, (
        f"no rate-limit banner after 8 submits ({shot(page, screenshot_dir, 'contact-limit')})"
    )
    assert banner_status == 429, banner_status
    expect(page.locator(".cbanner.err")).to_be_visible()
    shot(page, screenshot_dir, "contact-limit-360")
    assert not [e for e in page.errors if "429" not in e], page.errors  # type: ignore[attr-defined]
