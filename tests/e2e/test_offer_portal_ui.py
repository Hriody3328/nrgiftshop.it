"""Offers in the owner portal in a real browser (plan-010 OF-E).

List with status cards and the seeded offers, click into an offer (no page reload, D0011), the
R18 numbers on the detail, New offer (search a product, add it, value + qty, live preview, Save
behind the password), End now (confirm page), Duplicate opens with empty dates, the products table
shows the "Offer price" column, and a layout sweep at 390 / 1280 px (no horizontal scroll, no
console errors).

The seed is `offer_seed.seed_offers()` (ACTIVE zz-winter, SCHEDULED zz-spring, ENDED zz-autumn).
The portal is English. Run with `-m mobile` against the e2e server (see test_coupon_portal_ui.py).
"""

import re
import secrets
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from offer_seed import cleanup_portal_offers, seed_offers
from playwright.sync_api import Browser, BrowserContext, Page, expect
from spa import page_change
from test_coupon_portal_ui import _login, _no_real_errors, _open, _problems, _reauth_if_asked
from test_mobile_layout import WIDTHS
from test_spa_nav import mark, same_document

pytestmark = pytest.mark.mobile

HEIGHT = 800
TAIL = secrets.token_hex(3)
SLUG = f"zz-e2e-{TAIL}"


@pytest.fixture(scope="module")
def seeded() -> dict[str, Any]:
    return seed_offers()


@pytest.fixture
def new_context(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int = 390) -> BrowserContext:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        return context

    yield _make
    for context in contexts:
        context.close()


def _click(page: Page, loc: Any, password: str = "") -> None:
    with page_change(page):
        loc.click()
    page.wait_for_load_state("networkidle")
    if password:
        _reauth_if_asked(page, password)


def _row(page: Page, slug: str) -> Any:
    """The list row of the offer with this slug (older winter offers keep the title)."""
    return page.locator(".of-row").filter(
        has=page.locator(".cp-name", has_text=re.compile(f"^{slug}$"))
    )


def _pill(page: Page) -> Any:
    return page.locator(".p-edithead .p-pill")


def test_list_and_detail_without_reload(
    new_context, e2e_base_url: str, owner_credentials, seeded, screenshot_dir: Path
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    page, errors = _login(new_context, base, email, password)
    _open(page, base, "/portal/offers/")
    expect(page.locator("h1.p-h1")).to_contain_text("Offers")
    cards = page.locator(".of-stats .s-stat")
    assert cards.count() >= 3, "status cards are missing"
    texts = " ".join(cards.all_inner_texts()).lower()
    for word in ("active", "scheduled", "ended"):
        assert word in texts, (word, texts)
    for slug in ("zz-winter", "zz-spring", "zz-autumn"):
        expect(_row(page, slug)).to_have_count(1)
    expect(_row(page, "zz-winter").locator(".p-pill").first).to_have_text("Active")
    expect(_row(page, "zz-spring").locator(".p-pill").first).to_have_text("Scheduled")
    expect(_row(page, "zz-autumn").locator(".p-pill").first).to_have_text("Ended")
    page.screenshot(path=str(screenshot_dir / "offer_portal_list.png"))

    mark(page)
    _click(page, _row(page, "zz-winter").locator("a.s-link"))
    assert same_document(page), "the offer detail reloaded the page"
    assert re.search(r"/portal/offers/\d+/$", page.url), page.url
    expect(page.locator("h1.p-h1")).to_contain_text("ZZ Winter")
    expect(_pill(page)).to_have_text("Active")
    totals = page.locator(".of-totals")
    expect(totals).to_contain_text("Offer qty")
    values = {
        totals.locator("div").nth(i).locator("dt").inner_text(): totals.locator("div")
        .nth(i)
        .locator("dd")
        .inner_text()
        for i in range(totals.locator("div").count())
    }
    assert values["Offer qty"] == "10", values
    assert values["Sold"] == "0" and values["Left"] == "10", values
    expect(page.locator(".of-prod")).to_have_count(2)
    expect(page.locator(".of-price").first).to_contain_text("€15.00")
    page.screenshot(path=str(screenshot_dir / "offer_portal_detail.png"))
    # the back arrow returns to the list, again without a reload
    _click(page, page.locator(".p-back"))
    assert same_document(page)
    assert page.url.rstrip("/").endswith("/portal/offers"), page.url
    _no_real_errors(errors)


def test_products_table_has_the_offer_price_column(
    new_context, e2e_base_url: str, owner_credentials, seeded
) -> None:
    email, password = owner_credentials
    page, errors = _login(new_context, e2e_base_url, email, password)
    _open(page, e2e_base_url, "/portal/products/?q=ZZ+Winter+Rosa")
    html = page.content()
    assert "Offer price" in html, "the Offer price column is missing from the products table"
    expect(page.locator("body")).to_contain_text("€15.00")
    _no_real_errors(errors)


def test_create_end_and_duplicate(
    new_context, e2e_base_url: str, owner_credentials, seeded, screenshot_dir: Path
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    cleanup_portal_offers()
    page, errors = _login(new_context, base, email, password)
    _open(page, base, "/portal/offers/")
    mark(page)
    _click(page, page.get_by_role("link", name="New offer").first, password)
    assert "/portal/offers/new/" in page.url, page.url
    assert same_document(page) or "/accounts/reauthenticate" not in page.url
    expect(page.locator("h1.p-h1")).to_have_text("New offer")

    page.fill("#id_title_it", f"Prova {TAIL}")
    page.fill("#id_title_en", f"E2E offer {TAIL}")
    page.fill("#id_slug", SLUG)
    ends = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M")
    page.fill("#id_ends_at", ends)
    page.fill("input[name=q][form=of-nobody]", "ZZ Portal")
    found = page.locator(".of-found .of-fr", has_text="ZZ Portal")
    expect(found).to_have_count(1, timeout=10000)
    found.locator("button", has_text="Add").click()
    block = page.locator("#of-blocks .of-block")
    expect(block).to_have_count(1, timeout=10000)
    expect(block).to_contain_text("ZZ Portal")
    row = block.locator(".of-var").first
    if not row.locator(".of-on input").is_checked():
        row.locator(".of-on").click()
    block.locator(".of-value input[type=text]").fill("25")
    row.locator(".of-qty input").fill("3")
    preview = page.locator("#of-preview")
    expect(preview).to_contain_text("25%", timeout=10000)
    expect(preview).to_contain_text("€6.00")  # 8.00 - 25 %
    page.screenshot(path=str(screenshot_dir / "offer_portal_form.png"), full_page=True)

    with page_change(page):
        page.locator("#offer-form .p-savebar button[type=submit]").click()
    page.wait_for_load_state("networkidle")
    _reauth_if_asked(page, password)
    if "/portal/offers/new" in page.url:  # the replay answered 422: send once more
        with page_change(page):
            page.locator("#offer-form .p-savebar button[type=submit]").click()
        page.wait_for_load_state("networkidle")
    assert re.search(r"/portal/offers/\d+/$", page.url), page.url
    expect(page.locator("h1.p-h1")).to_contain_text(f"E2E offer {TAIL}")
    expect(_pill(page)).to_have_text("Active")
    detail_url = page.url

    # End now: the confirm page, then the detail shows Ended
    _click(page, page.get_by_role("link", name="End now"), password)
    assert "/end/" in page.url, page.url
    expect(page.locator(".o-confirm-card")).to_contain_text("End offer now")
    _click(page, page.get_by_role("button", name="End offer now"), password)
    if "/end/" in page.url:
        _click(page, page.get_by_role("button", name="End offer now"))
    expect(_pill(page)).to_have_text("Ended", timeout=10000)
    assert page.url.rstrip("/") == detail_url.rstrip("/"), page.url

    # Duplicate opens the form with the dates empty and the title kept
    _click(page, page.get_by_role("link", name="Duplicate"), password)
    assert "/portal/offers/new/" in page.url and "from=" in page.url, page.url
    assert page.locator("#id_starts_at").input_value() == ""
    assert page.locator("#id_ends_at").input_value() == ""
    assert page.locator("#id_title_en").input_value() == f"E2E offer {TAIL}"
    _no_real_errors(errors)


@pytest.mark.parametrize("width", [390, 1280])
def test_layout_at_phone_and_desktop(
    new_context, e2e_base_url: str, owner_credentials, seeded, width: int
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    page, errors = _login(new_context, base, email, password)
    paths = ["/portal/offers/", f"/portal/offers/{seeded['winter_id']}/", "/portal/offers/new/"]
    for path in paths:
        _open(page, base, path)
        _reauth_if_asked(page, password)
        if "/accounts/reauthenticate" in page.url:
            _open(page, base, path)
        problems = _problems(page, width)
        assert not problems, f"{path} @ {width}px:\n  " + "\n  ".join(problems)
    assert tuple(WIDTHS)  # the shared widths stay the project's (360 / 390 / 768 / 1280)
    _no_real_errors(errors)
