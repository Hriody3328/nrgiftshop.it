"""Portal shell in a real browser: sidebar on its own, no top bar on desktop, full-width content,
profile menu (language, theme, account links) and the light / dark switch.

Same setup as test_catalogue_layout.py (running server + owner), run with `-m mobile`.
"""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, BrowserContext, Page
from test_mobile_layout import _login_as_owner, _watch_console

pytestmark = pytest.mark.mobile


@pytest.fixture
def make_page(browser: Browser, e2e_base_url: str, owner_credentials) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int, height: int = 900) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": height},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        page = context.new_page()
        _login_as_owner(page, e2e_base_url, *owner_credentials)
        assert "/accounts/login" not in page.url, "owner login failed"
        return page

    yield _make
    for context in contexts:
        context.close()


def theme(page: Page) -> str:
    return page.evaluate("document.documentElement.dataset.theme")


def test_desktop_has_no_top_bar_and_content_fills_the_screen(make_page, e2e_base_url) -> None:
    page = make_page(1440)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    assert not page.locator(".p-top").is_visible()
    side = page.locator(".p-side").bounding_box()
    main = page.locator(".p-main").bounding_box()
    page_box = page.locator(".p-page").bounding_box()
    assert side and main and page_box
    assert side["x"] == 0 and side["y"] == 0 and side["height"] >= 880  # full-height panel
    gap = page_box["x"] - (side["x"] + side["width"])
    assert 8 <= gap <= 40, f"gap between sidebar and content is {gap}px"
    assert page_box["x"] + page_box["width"] >= 1440 - 40  # fills the rest of the screen
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert not errors, errors


def test_sidebar_footer_holds_profile_and_theme_button(make_page, e2e_base_url) -> None:
    page = make_page(1440)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    foot = page.locator(".p-side-foot")
    assert foot.locator(".p-profile summary").is_visible()
    assert foot.locator("[data-theme-toggle]").is_visible()
    foot.locator(".p-profile summary").click()
    menu = foot.locator(".p-profile-menu")
    assert menu.is_visible()
    box = menu.bounding_box()
    foot_box = foot.bounding_box()
    assert box and foot_box and box["y"] + box["height"] <= foot_box["y"] + 1  # opens upward
    assert menu.locator("button[name='language']").count() == 2
    assert menu.locator("[data-theme-set]").count() == 3
    for href in ("password", "2fa", "logout"):
        assert menu.locator(f"a[href*='{href}']").count() == 1, href
    assert menu.locator("a[href='/']").count() == 1
    assert menu.locator("a").count() == 4
    page.keyboard.press("Escape")
    assert not menu.is_visible()
    foot.locator(".p-profile summary").click()
    page.locator(".p-main").click(position={"x": 5, "y": 300})
    assert not menu.is_visible()  # a click outside closes it


def test_dark_mode_toggle_changes_colours_and_survives_reload(make_page, e2e_base_url) -> None:
    page = make_page(1440)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    page.evaluate("window.nrTheme.set('light')")
    light_bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert theme(page) == "light"
    page.locator("[data-theme-toggle]").click()
    assert theme(page) == "dark"
    dark_bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert dark_bg != light_bg
    page.reload(wait_until="networkidle")
    assert theme(page) == "dark"  # remembered, no flash back to light
    page.locator(".p-side-foot .p-profile summary").click()
    page.locator(".p-side-foot [data-theme-set='light']").click()
    assert theme(page) == "light"
    page.evaluate("window.nrTheme.set('auto')")  # leave the browser as we found it


def test_theme_buttons_tell_screen_readers_which_is_active(make_page, e2e_base_url) -> None:
    page = make_page(1440)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    page.evaluate("window.nrTheme.set('dark')")
    pressed = page.evaluate(
        "[...document.querySelectorAll('.p-side-foot [data-theme-set]')]"
        ".map(b => b.dataset.themeSet + ':' + b.getAttribute('aria-pressed'))"
    )
    assert pressed == ["light:false", "dark:true", "auto:false"], pressed
    page.evaluate("window.nrTheme.set('auto')")


def test_dark_mode_pages_have_readable_text(make_page, e2e_base_url) -> None:
    page = make_page(1440)
    page.goto(f"{e2e_base_url}/portal/products/new/", wait_until="networkidle")
    page.evaluate("window.nrTheme.set('dark')")
    page.wait_for_timeout(400)  # colour transitions finish
    try:
        for selector in (".p-link", ".fld label", ".p-h1"):
            colour = page.evaluate(
                "s => getComputedStyle(document.querySelector(s)).color", selector
            )
            red, green, blue = (int(v) for v in colour[colour.index("(") + 1 : -1].split(",")[:3])
            assert (red + green + blue) / 3 > 140, f"{selector} is too dark in dark mode: {colour}"
    finally:
        page.evaluate("window.nrTheme.set('auto')")


@pytest.mark.parametrize("width", [360, 390, 768])
def test_phone_keeps_top_bar_and_profile_menu_works(make_page, e2e_base_url, width) -> None:
    page = make_page(width, 800)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    assert page.locator(".p-top").is_visible()
    assert not page.locator(".p-side").is_visible()
    summary = page.locator(".p-top .p-profile summary")
    box = summary.bounding_box()
    assert box and box["width"] >= 44 and box["height"] >= 44
    summary.click()
    menu = page.locator(".p-top .p-profile-menu")
    assert menu.is_visible()
    for button in menu.locator("button").all():
        size = button.bounding_box()
        assert size and size["width"] >= 44 and size["height"] >= 44
    menu_box = menu.bounding_box()
    assert menu_box and menu_box["x"] >= 0 and menu_box["x"] + menu_box["width"] <= width
    menu.locator("[data-theme-set='dark']").click()
    assert theme(page) == "dark"
    page.evaluate("window.nrTheme.set('auto')")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert not errors, errors
