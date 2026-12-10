"""Portal shell in a real browser: sidebar on its own, no top bar on desktop, full-width content,
profile menu (language, theme, account links) and the light / dark switch.

Same setup as test_catalogue_layout.py (running server + owner), run with `-m mobile`.
"""

import itertools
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
def test_phone_has_only_the_bottom_bar_and_more_holds_the_account(
    make_page, e2e_base_url, width
) -> None:
    """Phones / tablets: no top bar, only the bottom bar. More opens a sheet with the account
    (name, language, theme, password, 2FA, log out) and every menu page as icon tiles."""
    page = make_page(width, 800)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    assert page.locator(".p-top").count() == 0
    assert page.locator(".p-bottom").is_visible()
    assert not page.locator(".p-side").is_visible()
    heading = page.locator(".p-h1").bounding_box()
    assert heading and heading["y"] < 60, "content starts at the top (no bar above it)"
    page.locator(".p-bottom [data-sheet-open='more-sheet']").click()
    sheet = page.locator("#more-sheet")
    page.wait_for_timeout(350)
    assert sheet.locator(".p-ms-who strong").is_visible()
    tiles = sheet.locator(".p-ms-tile")
    assert tiles.count() >= 10
    for tile in tiles.all()[:6]:
        assert tile.locator("svg.pi").count() == 1, "every tile has an icon"
        size = tile.bounding_box()
        assert size and size["height"] >= 44 and size["width"] >= 44
    assert sheet.locator(".p-ms-tile.on[aria-current='page']").count() == 1
    for button in sheet.locator(".p-ms-prefs button").all():
        size = button.bounding_box()
        assert size and size["width"] >= 44 and size["height"] >= 44
    assert sheet.locator(".p-ms-account a").count() == 4  # password, 2FA, view site, log out
    sheet.locator("[data-theme-set='dark']").click()
    assert theme(page) == "dark"
    page.evaluate("window.nrTheme.set('auto')")
    page.keyboard.press("Escape")
    page.wait_for_timeout(350)
    assert not sheet.locator(".p-ms-who strong").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert not errors, errors


@pytest.mark.parametrize("width", [360, 390])
def test_phone_search_bar_tucks_into_a_corner_button(make_page, e2e_base_url, width) -> None:
    """Phones: scrolled past the search bar, a search button shows in the top corner; it brings the
    bar back floating at the top (search focused and wide, no view switch, Filters popover works);
    the hide button tucks it away again, and at the top of the page the bar is back in its place."""
    page = make_page(width, 800)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    fab = page.locator("[data-find-open]")
    bar = page.locator("#p-filterbar")
    assert fab.is_hidden()
    page.evaluate("window.scrollTo(0, 900)")
    fab.wait_for(state="visible")
    page.wait_for_timeout(300)  # the button grows in (.2 s)
    box = fab.bounding_box()
    assert box and box["y"] < 40 and box["x"] + box["width"] > width - 30 and box["width"] >= 44
    y = page.evaluate("scrollY")
    fab.click()
    page.wait_for_function("document.getElementById('p-filterbar').classList.contains('is-float')")
    assert fab.is_hidden() and page.evaluate("scrollY") == y  # nothing under it moved
    page.wait_for_timeout(300)  # the bar slides in (.2 s)
    top = bar.bounding_box()
    assert top and top["y"] == 0 and top["x"] == 0 and top["width"] == width  # on the top edge
    assert page.evaluate("document.activeElement.type") == "search"
    assert bar.locator(".p-seg").is_hidden()  # no view switch here: the search box takes the room
    assert (bar.locator(".p-search").bounding_box() or {"width": 0})["width"] > width / 2
    for sel in ("[data-filters-toggle]", "[data-find-close]"):
        for b in bar.locator(sel).all():
            r = b.bounding_box()
            assert r and r["width"] >= 44 and r["height"] >= 44, sel
    bar.locator("[data-filters-toggle]").click()
    assert page.locator("#p-filters.is-pop").is_visible()
    page.keyboard.press("Escape")
    assert page.locator("#p-filters.is-pop").count() == 0
    assert "is-float" in (bar.get_attribute("class") or "")  # Escape closed only the popover
    bar.locator("[data-find-close]").click()
    fab.wait_for(state="visible")
    assert "is-float" not in (bar.get_attribute("class") or "")
    page.evaluate("window.scrollTo(0, 0)")
    fab.wait_for(state="hidden")
    # a search from the floating bar goes to the top: bar in its place, text and caret kept
    page.evaluate("window.scrollTo(0, 900)")
    fab.wait_for(state="visible")
    fab.click()
    box = bar.locator(".p-search input")
    with page.expect_response(lambda r: "q=zzqx" in r.url):
        box.press_sequentially("zzqx", delay=40)
    page.wait_for_function("scrollY === 0")
    page.wait_for_function("!document.getElementById('p-filterbar').classList.contains('is-float')")
    assert fab.is_hidden() and box.input_value() == "zzqx"
    assert page.evaluate("document.activeElement.name") == "q"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert not errors, errors


def test_phone_products_toolbar_is_one_row_with_a_filter_popover(make_page, e2e_base_url) -> None:
    """Phone: search, Table | Site view and the filter button share one row; the filter button
    opens a popover (filters, Select, Export); a tap outside only closes it."""
    page = make_page(390, 844)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    url = page.url
    tops = [
        page.locator(sel).bounding_box()["y"]
        for sel in (".p-search input", ".p-filterbar .p-seg", "[data-filters-toggle]")
    ]
    assert max(tops) - min(tops) < 8, tops
    assert not page.locator(".p-head-acts .p-act").first.is_visible()
    pop = page.locator("#p-filters")
    assert not pop.is_visible()
    page.locator("[data-filters-toggle]").click()
    assert pop.is_visible()
    assert pop.locator(".p-filter-more [data-select-toggle]").is_visible()
    assert pop.locator(".p-filter-more a[href*='export']").is_visible()
    box = pop.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390
    page.mouse.click(200, 700)  # over a row: closes the popover, does not open the product
    page.wait_for_timeout(300)
    assert not pop.is_visible()
    assert page.url == url
    page.locator("[data-filters-toggle]").click()
    page.keyboard.press("Escape")
    assert not pop.is_visible()
    assert not errors, errors


ACTIVE_OPTION = (
    "document.getElementById(document.activeElement.getAttribute('aria-activedescendant'))"
    ".textContent"
)


def combo(name: str) -> str:
    return f".p-combo:has(select[name='{name}'])"


def focused_label(page: Page) -> str | None:
    return page.evaluate("document.activeElement.getAttribute('aria-label')")


def test_products_header_and_filter_bar_layout(make_page, e2e_base_url) -> None:
    """Row 1: title + count, then Select / Export / New on the right.
    Row 2: one filter card with search, the four dropdowns and Table | Site view, on one line."""
    page = make_page(1440, 900)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")

    def box(sel: str) -> dict:
        b = page.locator(sel).first.bounding_box()
        assert b, sel
        return b

    def mid(b: dict) -> float:
        return b["y"] + b["height"] / 2

    title, new = box(".p-products .p-h1"), box(".p-products .p-new")
    assert abs(mid(title) - mid(new)) <= 6 and new["x"] > 1000
    combos = [box(f"{combo(n)} .p-combo-input") for n in ("cat", "status", "tag", "sort")]
    row = [box(".p-search input"), *combos, box(".p-filterbar .p-seg")]
    centres = [mid(b) for b in row]
    assert max(centres) - min(centres) <= 6, f"filter bar is not one row: {centres}"
    assert all(a["x"] < b["x"] for a, b in itertools.pairwise(row)), "filter bar order"
    assert mid(row[0]) > mid(title) + 20, "filters sit under the title row"


def test_dropdown_is_searchable_and_keyboard_driven(make_page, e2e_base_url) -> None:
    """Long dropdowns get a search box. ArrowDown opens / moves, Enter picks, Escape restores,
    Tab moves on."""
    page = make_page(1440, 900)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    cat = page.locator(f"{combo('cat')} .p-combo-input")
    status = page.locator(f"{combo('status')} .p-combo-input")
    assert cat.get_attribute("role") == "combobox"
    page.locator(".p-search input").focus()
    page.keyboard.press("Tab")
    assert focused_label(page) == cat.get_attribute("aria-label")
    page.keyboard.press("ArrowDown")
    assert cat.get_attribute("aria-expanded") == "true"
    first = page.evaluate(ACTIVE_OPTION)
    page.keyboard.press("ArrowDown")
    second = page.evaluate(ACTIVE_OPTION)
    assert first != second, "ArrowDown moves to the next option"
    page.keyboard.press("Escape")
    assert cat.get_attribute("aria-expanded") == "false"
    page.keyboard.press("Tab")  # a closed dropdown lets Tab go to the next field
    assert focused_label(page) == status.get_attribute("aria-label")
    # typing filters (accent and case blind) and Enter picks the first hit -> the list narrows
    name = page.locator(f"{combo('cat')} option:not([value=''])").first.inner_text().strip()
    total = page.locator(".p-count").inner_text()
    cat.click()
    page.keyboard.type(name[:3].upper())
    shown = page.locator(".p-combo.open .p-combo-opt:visible")
    assert 1 <= shown.count() < page.locator(".p-toolbar select[name='cat'] option").count()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    assert "cat=" in page.url and "cat=&" not in page.url
    assert page.locator(".p-count").inner_text() != total
    assert not errors, errors


def list_reload(response) -> bool:
    return "/portal/products/" in response.url and response.request.method == "GET"


def start_at_twenty_rows(page) -> None:
    """The rows-per-page choice is stored per user; a run that stopped half way (or a person
    using the e2e account) can leave it at 100. Put it back to 20 so the page counts hold."""
    if page.locator("#p-perpage").input_value() == "20":
        return
    page.locator(".p-perpage .p-combo-input").click()
    with page.expect_response(list_reload):
        page.locator(".p-combo.open .p-combo-opt", has_text="20").first.click()
    page.wait_for_selector("#p-results:not(.htmx-request)")


def test_product_list_has_numbered_pages(make_page, e2e_base_url) -> None:
    """Desktop / tablet: 20 rows per page and a numbered pager (scrolling loads nothing)."""
    for width in (1440, 768):
        page = make_page(width, 900)
        page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
        total = int(page.locator(".p-count").inner_text())
        if total <= 20:
            pytest.skip("needs more than 20 products (run seed_demo)")
        start_at_twenty_rows(page)
        cards = ".p-table tbody tr:visible, .p-grid > li"
        assert page.locator(cards).count() == 20
        page.mouse.wheel(0, 20000)
        page.wait_for_timeout(400)
        assert page.locator(cards).count() == 20, "scrolling must not load more rows"
        assert page.locator(".p-pages [aria-current='page']").inner_text() == "1"
        for button in page.locator(".p-pages .p-page-btn").all():
            box = button.bounding_box()
            assert box and box["height"] >= (44 if width < 1024 else 30)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.locator(".p-pages a[rel='next']").click()  # swapped in place (HTMX), no reload
        page.wait_for_url("**page=2**")
        page.wait_for_selector("#p-results:not(.htmx-request) .p-pages [aria-current='page']")
        assert "page=2" in page.url
        assert page.locator(".p-pages [aria-current='page']").inner_text() == "2"


@pytest.mark.parametrize("view", ["table", "site"])
def test_phone_list_loads_more_while_scrolling(make_page, e2e_base_url, view) -> None:
    """Phones: no numbered pager; the next page is appended when the end comes near, the URL stays
    and the end says how many were shown. Past data-keep items the pages far above are taken out
    and come back when scrolling up. (data-keep is 100; one page here, so demo data is enough.)"""
    page = make_page(390, 844)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/?view={view}", wait_until="networkidle")
    total = int(page.locator(".p-count").inner_text())
    items = "#p-rows > tr" if view == "table" else "#grid > li"
    per = page.locator(items).count()
    if total <= 2 * per:
        pytest.skip("needs more than two pages of products (run seed_demo)")
    url = page.url
    assert not page.locator(".p-pager").is_visible()
    page.evaluate(f"document.getElementById('p-more').dataset.keep = '{per}'")
    ids_js = "els => els.map(e => e.value)"
    first_ids = page.locator(f"{items} input[data-select-item]").evaluate_all(ids_js)
    seen: list[str] = []
    most = 0
    for _ in range(200):
        shown = page.locator(f"{items} input[data-select-item]").evaluate_all(ids_js)
        seen += [i for i in shown if i not in seen]
        most = max(most, len(shown))
        if "is-end" in (page.locator("#p-more").get_attribute("class") or ""):
            break
        page.evaluate("window.scrollBy(0, 500)")
        page.wait_for_timeout(120)
    assert len(seen) == total  # every product came by, once
    assert str(total) in page.locator("#p-more").inner_text()
    assert most < total  # pages far above were taken out on the way down
    assert page.locator(".p-loadless").count() == 1
    # back to the top: the first page comes back, nothing is shown twice
    for _ in range(200):
        if page.evaluate("window.scrollY") == 0 and page.locator(".p-loadless").is_hidden():
            break
        page.evaluate("window.scrollBy(0, -500)")
        page.wait_for_timeout(120)
    shown = page.locator(f"{items} input[data-select-item]").evaluate_all(ids_js)
    assert shown[: len(first_ids)] == first_ids
    assert len(shown) == len(set(shown))
    assert page.url == url
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert not errors, errors


@pytest.mark.parametrize("width", [1440, 390])
def test_search_filters_while_typing(make_page, e2e_base_url, width) -> None:
    """Typing in the search box filters the list without Enter and without a reload; the box keeps
    focus, the count and the URL follow, and clearing the box brings everything back."""
    page = make_page(width, 900)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    total = page.locator("#p-count").inner_text()
    page.evaluate("window.__same_document = true")
    box = page.locator(".p-search input")
    box.click()
    with page.expect_response(lambda r: "q=bouquet" in r.url):
        box.press_sequentially("bouquet", delay=40)
    page.wait_for_selector("#p-list:not(.htmx-request)")
    page.wait_for_timeout(300)
    shown = int(page.locator("#p-count").inner_text())
    assert 0 < shown < int(total)
    names = page.locator("#p-rows > tr .p-rowtext strong").all_inner_texts()
    assert names and all("bouquet" in n.lower() for n in names)
    assert "q=bouquet" in page.url and "cat=" not in page.url
    assert page.evaluate("document.activeElement.name") == "q"
    assert page.evaluate("window.__same_document") is True, "no page reload"
    with page.expect_response(lambda r: "/portal/products/" in r.url and "q=" not in r.url):
        box.fill("")
    page.wait_for_timeout(300)
    assert page.locator("#p-count").inner_text() == total
    assert not errors, errors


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
    assert 14 <= size <= 15.5, f"menu font is {size}px"  # sidebar v3: larger type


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
    link.scroll_into_view_if_needed()  # the click would scroll anyway; measure after it
    page.wait_for_timeout(200)
    before = page.evaluate("document.querySelector('.p-side-nav').scrollTop")
    assert before > 0
    with page.expect_navigation():
        link.click()
    page.wait_for_load_state("networkidle")
    assert "/portal/purchases/" in page.url
    top = page.evaluate("document.querySelector('.p-side-nav').scrollTop")
    assert abs(top - before) <= 3, f"menu jumped: scrollTop is {top}, expected about {before}"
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


def test_rows_per_page_menu(make_page, e2e_base_url) -> None:
    """Rows per page (20 / 30 / 50 / 100 / 500) is a keyboard dropdown that applies at once and is
    remembered; on a tablet it is 44 px tall (phones scroll-load instead). The test puts the setting
    back to 20."""
    for width in (1440, 768):
        page = make_page(width, 900)
        page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
        if int(page.locator(".p-count").inner_text()) <= 20:
            pytest.skip("needs more than 20 products (run seed_demo)")
        start_at_twenty_rows(page)
        menu = page.locator(".p-perpage .p-combo-input")
        box = menu.bounding_box()
        assert box and box["height"] >= (44 if width < 768 else 30)
        values = page.locator("#p-perpage option").all_inner_texts()
        assert values == ["20", "30", "50", "100", "500"]
        menu.click()
        page.keyboard.press("ArrowDown")  # 20 -> 30
        with page.expect_response(list_reload):
            page.keyboard.press("Enter")
        page.wait_for_selector("#p-results:not(.htmx-request)")
        page.wait_for_timeout(300)  # past htmx's settle step, which resets class attributes
        # only the dropdown shows: the native <select> stays hidden after the swap (it came back
        # as a second "30" box once)
        assert page.locator("#p-perpage").evaluate("s => getComputedStyle(s).opacity") == "0"
        assert page.locator(".p-perpage .p-combo-input").count() == 1
        rows = ".p-table tbody tr:visible, .p-grid > li"
        try:
            assert page.locator(rows).count() == 30
            page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
            assert page.locator(rows).count() == 30, "the choice is remembered"
        finally:
            page.locator(".p-perpage .p-combo-input").click()
            with page.expect_response(list_reload):
                page.locator(".p-combo.open .p-combo-opt", has_text="20").first.click()
            page.wait_for_selector("#p-results:not(.htmx-request)")
        assert page.locator(rows).count() == 20


def test_pager_keeps_the_scroll_position_and_rows_open_the_product(make_page, e2e_base_url) -> None:
    """Next page / sort swap the list in place: no reload, the pager stays where it was clicked.
    A click on an empty part of a row opens the product."""
    page = make_page(1440, 900)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    start_at_twenty_rows(page)
    if page.locator(".p-pages a[rel='next']").count() == 0:
        pytest.skip("needs a second page (run seed_demo, 20 rows per page)")
    page.evaluate("window.__same_document = true")
    nxt = page.locator(".p-pages a[rel='next']")
    nxt.scroll_into_view_if_needed()
    before = nxt.bounding_box()
    nxt.click()
    page.wait_for_url("**page=2**")
    page.wait_for_selector("#p-results:not(.htmx-request) .p-pages [aria-current='page']")
    after = page.locator(".p-pages [aria-current='page']").bounding_box()
    assert page.evaluate("window.__same_document === true"), "the page was reloaded"
    assert before and after and abs(after["y"] - before["y"]) < 60, (before, after)
    assert page.locator(".p-pages [aria-current='page']").inner_text() == "2"
    assert page.evaluate("document.activeElement.getAttribute('aria-current')") == "page"
    page.go_back()
    page.wait_for_url(lambda u: "page=2" not in u)
    page.wait_for_selector(".p-pages [aria-current='page']:text-is('1')")
    # a click on the category cell opens the product edit page
    href = page.locator("table.p-dg tbody tr").first.locator(".p-rowlink").get_attribute("href")
    with page.expect_navigation():
        page.locator("table.p-dg tbody tr").first.locator(".p-col-category").click()
    assert page.url.endswith(href)
    assert not errors, errors
