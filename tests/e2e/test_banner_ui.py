"""Home & banners in a real browser (plan-009 slice A, "Verification" UI steps 1-6).

1. Sidebar -> the list without a reload (D0011); layout of the list, the slot picker and the editor
   at 360 / 390 / 768 / 1280 px (no horizontal scroll, taps >= 44 px on phones, no console errors).
2-4. New hero with an image, live preview (desktop / mobile, IT / EN), Save draft, Publish.
5. The storefront hero in IT and EN at 360 and 1280, with its image preload.
6. End now (the built-in hero is back), Duplicate, Delete.

The seed and the clean-up are in `banner_seed.py`. The portal is English. Run with `-m mobile`
against the e2e server; the tests of this module run in file order.
"""

import re
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from banner_seed import PREFIX, cleanup_banners, foreign_live, seed_live_banner
from ops_seed import clear_rate_buckets
from PIL import Image
from playwright.sync_api import Browser, BrowserContext, Page, expect
from spa import page_change
from test_coupon_portal_ui import _login, _no_real_errors, _open, _problems
from test_mobile_layout import WIDTHS, _watch_console
from test_spa_nav import click_menu, mark, same_document, settled
from test_storefront_ui import dismiss_cookie_bar

pytestmark = pytest.mark.mobile

HEIGHT = 800
STAMP = secrets.token_hex(3)
NAME = f"{PREFIX} {STAMP}"
HEADLINE_IT = f"Regalo di prova {STAMP}"
HEADLINE_EN = f"Test gift {STAMP}"
SLOW = 10000


@pytest.fixture(scope="module", autouse=True)
def banners() -> Iterator[None]:
    cleanup_banners()
    others = foreign_live()
    assert not others, f"live banners of someone else would hide the built-in default: {others}"
    clear_rate_buckets()
    try:
        yield
    finally:
        assert cleanup_banners() == 0


@pytest.fixture(scope="module")
def image_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("banner") / "hero-dark.jpg"
    Image.new("RGB", (1920, 800), (40, 24, 30)).save(path, "JPEG", quality=85)
    return path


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


def _click(page: Page, loc: Any) -> None:
    """A boosted click or submit. No "networkidle" here: after a swap that adds the preview's
    sandboxed srcdoc iframe Playwright never reports it; the tests wait for content instead."""
    with page_change(page):
        loc.click()
    assert "/accounts/reauthenticate" not in page.url, page.url


def _pill(page: Page) -> Any:
    return page.locator(".p-edithead .p-pill")


def _sweep(page: Page, label: str) -> None:
    """No horizontal scroll (and taps >= 44 px on phones) at every project width."""
    found = []
    for width in WIDTHS:
        found += [f"{width}px: {p}" for p in _problems(page, width)]
    page.set_viewport_size({"width": 1280, "height": HEIGHT})
    assert not found, f"{label}:\n  " + "\n  ".join(found)


def _now_card(page: Page, label: str) -> Any:
    return page.locator(".bn-now-card").filter(
        has=page.locator(".bn-now-label", has_text=re.compile(f"^{label}$", re.I))
    )


# --- 1: sidebar, list, slot picker, empty editor -----
def test_sidebar_list_picker_and_editor_layout(
    new_context, e2e_base_url: str, owner_credentials, screenshot_dir: Path
) -> None:
    email, password = owner_credentials
    page, errors = _login(new_context, e2e_base_url, email, password)
    page.set_viewport_size({"width": 1280, "height": HEIGHT})
    _open(page, e2e_base_url, "/portal/")
    mark(page)
    click_menu(page, "/portal/banners/")
    page.wait_for_url("**/portal/banners/")
    settled(page)
    assert same_document(page), "the banners list reloaded the page"
    expect(page.locator("h1.p-h1")).to_contain_text("Home & banners")
    cards = page.locator(".bn-now-card")
    expect(cards).to_have_count(3)
    for card in cards.all():
        expect(card).to_contain_text("Built-in default")
    page.screenshot(path=str(screenshot_dir / "banner_list.png"))
    _sweep(page, "list")

    _click(page, page.locator(".p-head a", has_text="New banner"))
    assert same_document(page), "the slot picker reloaded the page"
    expect(page.locator(".bn-pick-cards .bn-now-card")).to_have_count(3)
    _sweep(page, "slot picker")

    _click(page, page.locator(".bn-pick-cards a", has_text="Hero"))
    assert same_document(page), "the editor reloaded the page"
    expect(page.locator("#banner-form")).to_be_visible()
    expect(page.locator("iframe.bn-frame")).to_be_visible()
    _sweep(page, "new editor")
    _no_real_errors(errors)
    assert not [e for e in errors if "Content Security Policy" in e], errors


# --- 2-4: create, preview, draft, publish -----
def test_create_preview_draft_and_publish(
    new_context, e2e_base_url: str, owner_credentials, image_file: Path, screenshot_dir: Path
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    page, errors = _login(new_context, base, email, password)
    page.set_viewport_size({"width": 1280, "height": HEIGHT})
    _open(page, base, "/portal/banners/")
    mark(page)
    _click(page, page.locator(".p-head a", has_text="New banner"))
    _click(page, page.locator(".bn-pick-cards a", has_text="Hero"))

    page.fill("#id_name", NAME)
    page.fill("#id_headline_it", HEADLINE_IT)
    page.fill("#id_headline_en", HEADLINE_EN)
    page.fill("#id_cta_text_it", "Scopri")
    page.select_option("#id_cta_kind", "shop")
    page.set_input_files("#id_image", str(image_file))

    frame = page.frame_locator("iframe.bn-frame")
    expect(frame.locator("h1")).to_contain_text(HEADLINE_IT, timeout=SLOW)
    expect(frame.locator("img[data-bn-src=main]")).to_have_attribute(
        "src", re.compile("^data:"), timeout=SLOW
    )
    page.screenshot(path=str(screenshot_dir / "banner_editor_desktop.png"))

    page.locator("[data-bn-device=mobile]").click()
    expect(page.locator("[data-bn-device=mobile]")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("iframe.bn-frame")).to_have_css("width", "390px")
    expect(frame.locator("img[data-bn-src=main]")).to_have_attribute("src", re.compile("^data:"))

    page.locator("[data-bn-lang=en]").click()
    expect(frame.locator("h1")).to_contain_text(HEADLINE_EN, timeout=SLOW)
    expect(frame.locator("img[data-bn-src=main]")).to_have_attribute(
        "src", re.compile("^data:"), timeout=SLOW
    )
    expect(page.locator("iframe.bn-frame")).to_have_css("width", "390px")
    page.screenshot(path=str(screenshot_dir / "banner_editor_mobile_en.png"))

    _click(page, page.get_by_role("button", name="Save draft"))
    assert re.search(r"/portal/banners/\d+/$", page.url), page.url
    assert same_document(page), "saving the draft reloaded the page"
    expect(_pill(page)).to_have_text("Draft")
    expect(page.locator("[data-bn-thumb]")).to_have_attribute("src", re.compile("/media/banners/"))
    _sweep(page, "saved draft editor")

    _click(page, page.get_by_role("button", name="Publish…"))
    assert "/publish/" in page.url, page.url
    card = page.locator(".bn-confirm")
    expect(card).to_contain_text("Replaces now")
    expect(card).to_contain_text("Built-in default")
    _sweep(page, "publish confirm")
    _click(page, page.get_by_role("button", name="Publish", exact=True))
    expect(_pill(page)).to_have_text("Live")

    _click(page, page.locator(".p-back"))
    assert same_document(page), "publishing reloaded the page"
    expect(_now_card(page, "Hero")).to_contain_text(NAME)
    _sweep(page, "list with a live banner")
    _no_real_errors(errors)
    assert not [e for e in errors if "Content Security Policy" in e], errors


# --- 5: storefront -----
@pytest.fixture(scope="module")
def live_banner() -> dict[str, Any]:
    """A published hero made by the services (independent of the UI test above)."""
    return seed_live_banner(STAMP)


@pytest.mark.parametrize("width", [360, 1280])
@pytest.mark.parametrize("lang", ["it", "en"])
def test_storefront_hero(
    new_context,
    e2e_base_url: str,
    live_banner,
    screenshot_dir: Path,
    lang: str,
    width: int,
) -> None:
    page = new_context(width).new_page()
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/{lang}/", wait_until="networkidle")
    dismiss_cookie_bar(page)
    expect(page.locator(".hero h1")).to_contain_text(live_banner[f"headline_{lang}"])
    img = page.locator(".hero img[fetchpriority=high]")
    expect(img).to_have_count(1)
    expect(img).to_have_attribute("src", re.compile(r"^/media/banners/"))
    source = page.locator(".hero picture source")
    expect(source).to_have_count(1)
    wide, phone = img.get_attribute("src"), source.get_attribute("srcset")
    assert phone and phone.startswith("/media/banners/") and phone != wide, (wide, phone)

    preloads = {
        link.get_attribute("media"): link.get_attribute("href")
        for link in page.locator("head link[rel=preload][as=image]").all()
    }
    assert preloads == {"(max-width: 640px)": phone, "(min-width: 641px)": wide}, preloads
    # the preloaded file is the one the browser shows at this width
    expected = phone if width <= 640 else wide
    shown = img.evaluate("el => new URL(el.currentSrc).pathname")
    assert shown == expected, (width, shown, expected)
    loaded = img.evaluate("el => el.decode().then(() => el.naturalWidth > 0, () => false)")
    assert loaded, "the hero image is broken"
    scroll = page.evaluate("document.documentElement.scrollWidth")
    assert scroll <= width, f"horizontal scroll: {scroll} > {width}"
    page.screenshot(path=str(screenshot_dir / f"banner_home_{lang}_{width}.png"))
    assert not errors, errors


# --- 6: end, duplicate, delete -----
def test_end_duplicate_and_delete(
    new_context, e2e_base_url: str, owner_credentials, live_banner
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    clear_rate_buckets()
    page, errors = _login(new_context, base, email, password)
    _open(page, base, f"/portal/banners/{live_banner['id']}/")
    expect(_pill(page)).to_have_text("Live")
    _sweep(page, "live editor")
    page.set_viewport_size({"width": 390, "height": HEIGHT})

    mark(page)
    _click(page, page.get_by_role("link", name="End now"))
    assert "/end/" in page.url, page.url
    _sweep(page, "end confirm")
    page.set_viewport_size({"width": 390, "height": HEIGHT})
    _click(page, page.get_by_role("button", name="End now"))
    expect(_pill(page)).to_have_text("Ended")
    assert same_document(page), "ending reloaded the page"

    shop = new_context(390).new_page()
    shop_errors = _watch_console(shop)
    shop.goto(f"{base}/en/", wait_until="networkidle")
    expect(shop.locator(".hero h1")).to_contain_text("chosen in Florence.")
    assert not shop_errors, shop_errors

    _click(page, page.get_by_role("button", name="Duplicate"))
    assert re.search(r"/portal/banners/\d+/$", page.url), page.url
    assert f"/banners/{live_banner['id']}/" not in page.url, page.url
    expect(page.locator("h1.p-h1")).to_have_text(f"Copy of {live_banner['name']}")
    expect(_pill(page)).to_have_text("Draft")
    thumb = page.locator("[data-bn-thumb]")
    expect(thumb).to_be_visible()
    expect(thumb).to_have_attribute("src", re.compile("/media/banners/"))
    # decode() waits for the load and rejects a missing file, so this proves the copied image
    loaded = thumb.evaluate("el => el.decode().then(() => el.naturalWidth > 0, () => false)")
    assert loaded, "the copy has no image"

    _click(page, page.get_by_role("link", name="Delete"))
    assert "/delete/" in page.url, page.url
    _click(page, page.get_by_role("button", name="Delete"))
    assert page.url.rstrip("/").endswith("/portal/banners"), page.url
    assert same_document(page), "deleting reloaded the page"
    expect(page.locator(".bn-row", has_text=f"Copy of {live_banner['name']}")).to_have_count(0)
    expect(page.locator(".bn-row", has_text=live_banner["name"])).to_have_count(1)
    _no_real_errors(errors)
    assert not [e for e in errors if "Content Security Policy" in e], errors
