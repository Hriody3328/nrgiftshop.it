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


def test_products_toolbar_is_one_row_on_the_right(make_page, e2e_base_url) -> None:
    page = make_page(1440, 900)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    boxes = {
        name: page.locator(sel).first.bounding_box()
        for name, sel in {
            "title": ".p-products .p-h1",
            "search": ".p-toolbar input[type='search']",
            "cat": ".p-toolbar select[name='cat']",
            "status": ".p-toolbar select[name='status']",
            "tag": ".p-toolbar select[name='tag']",
            "sort": ".p-toolbar select[name='sort']",
            "new": ".p-products .p-new",
        }.items()
    }
    assert all(boxes.values()), boxes
    centres = [b["y"] + b["height"] / 2 for b in boxes.values() if b]
    assert max(centres) - min(centres) <= 6, f"toolbar is not one row: {centres}"
    assert boxes["search"]["x"] > 440, "search must sit on the right side"
    assert boxes["title"]["x"] < boxes["search"]["x"] < boxes["sort"]["x"] < boxes["new"]["x"]
    # filters work straight from the row: pick a category and the list narrows
    total = page.locator(".p-count").inner_text()
    value = page.locator(
        ".p-toolbar select[name='cat'] option:not([value=''])"
    ).first.get_attribute("value")
    with page.expect_navigation():
        page.select_option(".p-toolbar select[name='cat']", value)
    assert f"cat={value}" in page.url
    assert page.locator(".p-count").inner_text() != total


def test_phone_filters_fold_behind_a_button(make_page, e2e_base_url) -> None:
    page = make_page(390, 800)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    button = page.locator("[data-filters-toggle]")
    assert button.is_visible()
    assert not page.locator(".p-toolbar select[name='cat']").is_visible()
    box = button.bounding_box()
    assert box and box["height"] >= 44
    button.click()
    assert page.locator(".p-toolbar select[name='cat']").is_visible()
    assert button.get_attribute("aria-expanded") == "true"
    button.click()
    assert not page.locator(".p-toolbar select[name='cat']").is_visible()


def test_every_menu_item_has_an_icon_before_its_name(make_page, e2e_base_url) -> None:
    page = make_page(1440, 900)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    links = page.locator(".p-side-nav .p-link")
    assert links.count() >= 20
    missing = page.evaluate(
        "[...document.querySelectorAll('.p-side-nav .p-link')]"
        ".filter(a => !a.firstElementChild || !a.firstElementChild.matches('svg.pi')"
        " || a.firstElementChild.querySelector('circle:only-child'))"
        ".map(a => a.textContent.trim())"
    )
    assert missing == [], f"menu items without a proper icon: {missing}"
    size = page.evaluate(
        "parseFloat(getComputedStyle(document.querySelector('.p-side-nav .p-link-text')).fontSize)"
    )
    assert 13 <= size <= 14.5, f"menu font is {size}px"


def test_menu_can_be_hidden_to_an_icon_rail_and_comes_back(make_page, e2e_base_url) -> None:
    page = make_page(1440, 900)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    page.evaluate("localStorage.removeItem('nr-side')")
    page.reload(wait_until="networkidle")
    toggle = page.locator("[data-side-toggle]")
    open_width = page.locator(".p-side").bounding_box()["width"]
    open_left = page.locator(".p-page").bounding_box()["x"]
    assert toggle.get_attribute("aria-expanded") == "true"
    toggle.click()
    page.wait_for_timeout(350)
    assert page.evaluate("document.documentElement.dataset.side") == "collapsed"
    assert toggle.get_attribute("aria-expanded") == "false"
    rail = page.locator(".p-side").bounding_box()["width"]
    assert rail < 70 < open_width, (rail, open_width)
    assert page.locator(".p-page").bounding_box()["x"] < open_left - 100  # content grew
    text_box = page.locator(".p-side-nav .p-link-text").first.bounding_box()
    assert text_box and text_box["width"] <= 2  # names hidden, still read by screen readers
    assert page.locator(".p-side-nav .p-link").first.get_attribute("title")  # tooltip
    page.reload(wait_until="networkidle")  # the choice is remembered, no flash of the open menu
    assert page.evaluate("document.documentElement.dataset.side") == "collapsed"
    assert page.locator(".p-side").bounding_box()["width"] < 70
    page.locator("[data-side-toggle]").click()
    page.wait_for_timeout(350)
    assert page.locator(".p-side").bounding_box()["width"] >= open_width - 2
    assert page.evaluate("document.documentElement.dataset.side") is None


def test_menu_scroll_position_survives_opening_another_page(make_page, e2e_base_url) -> None:
    page = make_page(1440, 640)  # short window so the menu scrolls
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    page.evaluate("sessionStorage.removeItem('nr-side-scroll')")
    page.reload(wait_until="networkidle")
    nav = page.locator(".p-side-nav")
    closed = page.locator(".p-group:not(.is-open) > .p-ghead")
    while closed.count():
        closed.first.click()  # open every group so the menu is long enough to scroll
    assert page.evaluate(
        "(() => { const n = document.querySelector('.p-side-nav');"
        " return n.scrollHeight > n.clientHeight + 50; })()"
    )
    page.evaluate("document.querySelector('.p-side-nav').scrollTop = 160")
    page.wait_for_timeout(200)
    link = page.locator(".p-side-nav a.p-link[href='/portal/purchases/']")
    with page.expect_navigation():
        link.click()
    page.wait_for_load_state("networkidle")
    assert "/portal/purchases/" in page.url
    top = page.evaluate("document.querySelector('.p-side-nav').scrollTop")
    assert abs(top - 160) <= 3, f"menu jumped: scrollTop is {top}, expected about 160"
    assert nav.locator(".p-link.on").count() == 1
    # the open page's link is always in view, even when the saved position would hide it
    page.evaluate("document.querySelector('.p-side-nav').scrollTop = 0")
    page.wait_for_timeout(200)
    page.goto(f"{e2e_base_url}/portal/activity-log/", wait_until="networkidle")
    inside = page.evaluate(
        "(() => { const n = document.querySelector('.p-side-nav').getBoundingClientRect();"
        " const a = document.querySelector('.p-link.on').getBoundingClientRect();"
        " return a.top >= n.top - 1 && a.bottom <= n.bottom + 1; })()"
    )
    assert inside, "the current page's menu item is outside the visible menu"


def test_menu_groups_fold_open_and_remember_their_state(make_page, e2e_base_url) -> None:
    page = make_page(1440, 900)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    page.evaluate("sessionStorage.clear()")
    page.reload(wait_until="networkidle")
    catalogue = page.locator(".p-group[data-group='catalogue']")
    sales = page.locator(".p-group[data-group='sales']")
    assert catalogue.locator(".p-ghead").get_attribute("aria-expanded") == "true"  # holds this page
    assert sales.locator(".p-ghead").get_attribute("aria-expanded") == "false"
    assert not sales.locator(".p-link").first.is_visible()
    sales.locator(".p-ghead").click()
    assert sales.locator(".p-link").first.is_visible()
    page.reload(wait_until="networkidle")  # remembered, and no jump
    assert sales.locator(".p-link").first.is_visible()
    sales.locator(".p-ghead").click()
    assert not sales.locator(".p-link").first.is_visible()


def test_icon_rail_shows_a_group_flyout_on_hover(make_page, e2e_base_url) -> None:
    page = make_page(1440, 900)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    page.evaluate("localStorage.setItem('nr-side', 'collapsed')")
    page.reload(wait_until="networkidle")
    sales = page.locator(".p-group[data-group='sales']")
    assert not sales.locator(".p-link").first.is_visible()
    sales.locator(".p-ghead").hover()
    page.wait_for_timeout(150)
    link = sales.locator(".p-link").first
    assert link.is_visible()
    box = link.bounding_box()
    assert box and box["width"] > 100  # label visible inside the flyout
    page.evaluate("localStorage.removeItem('nr-side')")
