"""D0011 boosted navigation in a real browser: menus and buttons change the page without a reload,
a thin bar shows while it loads, page CSS and JS follow, back / forward work, and the things that
must load normally (downloads, logout, account pages, another shell) still do.

Same setup as test_portal_shell.py (running server + owner), run with `-m mobile`.
A page that was really reloaded loses `window.__spa`, which every check below sets first.
"""

import re
import time

import pytest
from playwright.sync_api import Page, Route, expect
from spa import page_change
from test_mobile_layout import _watch_console

pytestmark = pytest.mark.mobile


def mark(page: Page) -> None:
    """Remember this document, and record whether the loading bar ever runs."""
    page.evaluate(
        """() => {
        window.__spa = 1;
        window.__barSeen = false;
        const bar = document.querySelector('.nav-bar');
        if (bar) new MutationObserver(() => {
            if (bar.classList.contains('is-on')) window.__barSeen = true;
        }).observe(bar, { attributes: true });
    }"""
    )


def same_document(page: Page) -> bool:
    return page.evaluate("window.__spa === 1")


def settled(page: Page) -> None:
    """Wait until no boosted request is running and the page's CSS is in."""
    page.wait_for_function(  # a function, not an expression: the CSP forbids eval
        "() => !document.documentElement.classList.contains('nav-busy')"
        " && !document.documentElement.classList.contains('nav-wait')"
    )


def head_sheets(page: Page) -> list[str]:
    return page.evaluate(
        "Array.from(document.head.querySelectorAll('link[rel=stylesheet]'))"
        ".map(l => new URL(l.href).pathname)"
    )


def click_menu(page: Page, href: str) -> None:
    link = page.locator(f"#p-side-nav a[href='{href}']")
    if not link.is_visible():
        group = page.locator("#p-side-nav .p-group").filter(has=page.locator(f"a[href='{href}']"))
        group.locator(".p-ghead").click()
    link.click()


def test_sidebar_menu_changes_page_without_reload(make_page, e2e_base_url) -> None:
    page = make_page(1280)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    assert page.evaluate("document.body.dataset.shell") == "portal"
    mark(page)

    click_menu(page, "/portal/stock/")
    page.wait_for_url("**/portal/stock/")
    settled(page)
    assert same_document(page), "the browser reloaded the page"
    assert page.evaluate("window.__barSeen"), "the loading bar never showed"
    sheets = head_sheets(page)
    assert "/static/portal/stock.css" in sheets
    assert "/static/portal/css/orders.css" not in sheets  # the home page's own CSS is gone
    # stock.css is applied: the filter cards are laid out as a grid, not plain links
    assert page.evaluate("getComputedStyle(document.querySelector('.s-stats')).display") == "grid"
    assert (
        page.locator("#p-side-nav a[href='/portal/stock/']").get_attribute("aria-current") == "page"
    )
    assert "Stock" in page.title() or "Magazzino" in page.title()
    assert page.evaluate("document.activeElement.id") == "main"  # screen readers start at the page

    click_menu(page, "/portal/orders/")
    page.wait_for_url("**/portal/orders/")
    settled(page)
    assert same_document(page)
    # the orders list now shares stock.css's list pattern (owner 2026-12-23), so it keeps stock.css
    assert "/static/portal/css/orders.css" in head_sheets(page)
    assert "/static/portal/stock.css" in head_sheets(page)

    # the customers list shares stock.css's list pattern too (owner 2026-12-25); orders.css goes
    click_menu(page, "/portal/customers/")
    page.wait_for_url("**/portal/customers/")
    settled(page)
    assert same_document(page)
    sheets = head_sheets(page)
    assert "/static/portal/customers.css" in sheets
    assert "/static/portal/stock.css" in sheets
    assert "/static/portal/css/orders.css" not in sheets

    # products loads products.css (+ stock.css for the shared list pattern) but not
    # customers.css: the boosted swap drops it
    click_menu(page, "/portal/products/")
    page.wait_for_url("**/portal/products/")
    settled(page)
    assert same_document(page)
    sheets = head_sheets(page)
    assert "/static/portal/products.css" in sheets
    assert "/static/portal/customers.css" not in sheets
    assert not errors, errors


def test_back_and_forward_stay_in_the_page(make_page, e2e_base_url) -> None:
    page = make_page(1280)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    mark(page)
    click_menu(page, "/portal/stock/")
    page.wait_for_url("**/portal/stock/")
    settled(page)
    click_menu(page, "/portal/suppliers/")
    page.wait_for_url("**/portal/suppliers/")
    settled(page)

    page.go_back()
    page.wait_for_url("**/portal/stock/")
    page.wait_for_selector(".s-stats")
    settled(page)
    assert same_document(page)
    assert "/static/portal/stock.css" in head_sheets(page)
    assert (
        page.locator("#p-side-nav a[href='/portal/stock/']").get_attribute("aria-current") == "page"
    )

    page.go_back()
    page.wait_for_url(f"{e2e_base_url}/portal/")
    settled(page)
    assert same_document(page)

    page.go_forward()
    page.wait_for_url("**/portal/stock/")
    page.wait_for_selector(".s-stats")
    assert same_document(page)
    assert not errors, errors


def test_page_scripts_work_after_a_boosted_change(make_page, e2e_base_url) -> None:
    """stock.js is loaded once from <head>: the purchase form's product sheet opens and closes."""
    page = make_page(1280)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/purchases/", wait_until="networkidle")
    mark(page)
    page.locator("a[href='/portal/purchases/new/']").first.click()
    page.wait_for_url("**/portal/purchases/new/")
    settled(page)
    assert same_document(page)
    page.locator("[data-pfind-open]").first.click()
    assert page.locator("#pfind").is_visible()
    assert page.evaluate("document.activeElement.matches('[data-pfind-input]')")
    page.keyboard.press("Escape")
    assert page.locator("#pfind").is_hidden()
    # and back on another page the old sheet's keys do nothing
    click_menu(page, "/portal/stock/")
    page.wait_for_url("**/portal/stock/")
    settled(page)
    page.keyboard.press("Escape")
    assert not page.evaluate("document.body.classList.contains('s-noscroll')")
    assert not errors, errors


def test_sidebar_keeps_its_scroll_position(make_page, e2e_base_url) -> None:
    page = make_page(1280, 560)  # short screen: the menu scrolls
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    for head in page.locator("#p-side-nav .p-ghead").all():
        if head.get_attribute("aria-expanded") == "false":
            head.click()
    nav = page.locator("#p-side-nav")
    nav.evaluate("n => { n.scrollTop = n.scrollHeight; }")
    page.wait_for_timeout(100)
    before = nav.evaluate("n => n.scrollTop")
    assert before > 0, "the menu does not scroll at this height"
    mark(page)
    page.locator("#p-side-nav a.p-link").last.click()
    settled(page)
    assert same_document(page)
    after = page.locator("#p-side-nav").evaluate("n => n.scrollTop")
    assert abs(after - before) < 60, (before, after)


def test_menus_open_after_every_page_change(make_page, e2e_base_url) -> None:
    """Owner report 2026-12-20: after a page change the menu groups did not open until a refresh.
    Cause: the browser ran an old cached sidebar.js (a plain /static/ URL, which Caddy caches as
    immutable). Every script and stylesheet URL now carries ?v=<digest>, and the menus open on
    every page, however it was reached."""
    page = make_page(1280)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    urls = page.evaluate(
        "() => Array.from(document.querySelectorAll('script[src], link[rel=stylesheet]'))"
        ".map(e => e.getAttribute('src') || e.getAttribute('href'))"
    )
    code = [u for u in urls if u.split("?")[0].endswith((".js", ".css"))]
    assert code and all(re.search(r"\?v=[0-9a-f]{12}$", u) for u in code), code
    mark(page)
    for href in ("/portal/stock/", "/portal/orders/", "/portal/customers/"):
        with page_change(page):
            click_menu(page, href)
        assert same_document(page), href
        for group in page.locator("#p-side-nav .p-group").all():
            head = group.locator(".p-ghead")
            was_open = head.get_attribute("aria-expanded") == "true"
            for open_now in (not was_open, was_open):  # open / close it, then put it back
                head.click()
                expect(head).to_have_attribute("aria-expanded", "true" if open_now else "false")
                kids = group.locator(".p-kids")
                if open_now:
                    expect(kids).to_be_visible()
                else:
                    expect(kids).to_be_hidden()
        page.locator(".p-side-foot .p-profile summary").click()
        expect(page.locator(".p-side-foot .p-profile-menu")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".p-side-foot .p-profile-menu")).to_be_hidden()
    assert not errors, errors


def add_link(page: Page, link_id: str, href: str) -> None:
    """A link the page does not offer (to reach an error page), boosted like the others."""
    page.evaluate(
        """([id, href]) => {
        const a = document.createElement('a');
        a.id = id; a.href = href; a.textContent = id;
        document.getElementById('main').appendChild(a);
        htmx.process(a);
    }""",
        [link_id, href],
    )


def test_error_pages(browser, e2e_base_url) -> None:
    """A portal error page (403) is swapped in like any page; the 404 page belongs to the shop
    (another shell), so the browser loads it normally."""
    from test_mobile_layout import _login_as_owner

    context = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = context.new_page()
        errors = _watch_console(page)
        _login_as_owner(page, e2e_base_url, "e2e-ops-staff@example.it", "E2e-Ops-Staff-Pass-12345")
        page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
        mark(page)
        add_link(page, "x403", "/portal/users/")  # owner only
        page.locator("#x403").click()
        page.wait_for_url("**/portal/users/")
        settled(page)
        assert same_document(page)
        assert page.locator("#main").is_visible() and page.locator("#p-side-nav").is_visible()
        assert page.locator("a.btn[href='/']").is_visible()  # the 403 page's own button

        add_link(page, "x404", "/portal/orders/NOPE-000000/")
        page.locator("#x404").click()
        page.wait_for_url("**/portal/orders/NOPE-000000/")
        page.wait_for_load_state("load")
        assert not same_document(page)
        assert page.evaluate("document.body.dataset.shell") != "portal"
        assert not [e for e in errors if "403" not in e and "404" not in e], errors
    finally:
        context.close()


def test_downloads_logout_and_other_shells_load_normally(make_page, e2e_base_url) -> None:
    page = make_page(1280)
    page.goto(f"{e2e_base_url}/portal/products/", wait_until="networkidle")
    mark(page)
    with page.expect_download() as download:
        page.locator("#p-export").click()
    assert download.value.suggested_filename.endswith(".xlsx")
    assert same_document(page)

    # Change password opens in the portal's dialog, without a reload (owner 2026-12-31)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    mark(page)
    page.locator(".p-side-foot .p-profile summary").click()
    page.locator(".p-profile-menu a[href*='password']").click()
    page.locator("#pe-modal[open] .pw-change").wait_for()
    assert same_document(page)
    page.keyboard.press("Escape")

    # an account page is another shell (two-factor): it loads normally
    page.locator(".p-side-foot .p-profile summary").click()
    with page.expect_navigation():
        page.locator(".p-profile-menu a[href*='/2fa/']").click()
    assert not same_document(page)

    # signed out in another tab: the next click lands on the login page with a real load
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    mark(page)
    page.context.clear_cookies()
    click_menu(page, "/portal/stock/")
    page.wait_for_url("**/accounts/login/**")
    page.wait_for_load_state("load")
    assert not same_document(page)
    assert page.evaluate("document.body.dataset.shell") == "portal-auth"


def test_phone_bottom_bar_changes_page_without_reload(make_page, e2e_base_url) -> None:
    page = make_page(390, 844)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    mark(page)
    tab = page.locator(".p-tab[href='/portal/orders/']")
    tab.click()
    page.wait_for_url("**/portal/orders/")
    settled(page)
    assert same_document(page)
    assert page.locator(".p-tab[href='/portal/orders/']").get_attribute("aria-current") == "page"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.evaluate("window.scrollY") == 0
    assert not errors, errors


def test_phone_more_sheet_tile_changes_page_and_closes(make_page, e2e_base_url) -> None:
    page = make_page(360, 780)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    mark(page)
    page.locator("button[data-sheet-open='more-sheet']").click()
    tile = page.locator("#more-sheet a.p-ms-tile[href='/portal/suppliers/']")
    tile.click()
    page.wait_for_url("**/portal/suppliers/")
    settled(page)
    assert same_document(page)
    # htmx settles ids for 20 ms (the old classes first), so the sheet slides closed right after
    page.wait_for_function(
        "() => !document.getElementById('more-sheet').classList.contains('open')", timeout=2000
    )
    assert not page.evaluate("document.body.classList.contains('noscroll')")
    page.keyboard.press("Escape")  # nothing left open: no error
    assert not errors, errors


def watch_posts(page: Page) -> list[str]:
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    return posts


def test_boosted_form_posts_once_and_lands_on_the_list(make_page, e2e_base_url) -> None:
    page = make_page(1280)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/suppliers/new/", wait_until="networkidle")
    mark(page)
    page.evaluate(
        """() => {
        window.__inert = false;
        new MutationObserver(() => {
            if (document.body.hasAttribute('inert')) window.__inert = true;
        }).observe(document.body, { attributes: true });
    }"""
    )
    page.fill("#supplier-form input[name='name']", f"SPA e2e {int(time.time() * 1000)}")
    posts = watch_posts(page)
    page.locator("#supplier-form button.s-supnew-save").dblclick()  # a double tap sends one POST
    page.wait_for_url("**/portal/suppliers/")
    settled(page)
    assert same_document(page)
    assert len(posts) == 1, posts
    assert page.evaluate("window.__inert"), "the page was not locked while the POST was on its way"
    assert not page.evaluate("document.body.hasAttribute('inert')")
    assert page.locator(".p-messages li.success").is_visible()
    assert not errors, errors


def test_a_post_with_an_unknown_outcome_is_never_sent_again(make_page, e2e_base_url) -> None:
    """A proxy error (no portal page) or a lost connection: the buttons stay off, a banner asks to
    reload and check; nothing is sent again on its own."""
    page = make_page(390, 844)
    url = f"{e2e_base_url}/portal/suppliers/new/"

    def bad_gateway(route: Route) -> None:
        if route.request.method == "POST":
            route.fulfill(status=502, body="", content_type="text/plain")
        else:
            route.continue_()

    page.route(url, bad_gateway)
    page.goto(url, wait_until="networkidle")
    mark(page)
    page.fill("#supplier-form input[name='name']", "never saved")
    requests: list[str] = []
    page.on("request", lambda r: requests.append(f"{r.method} {r.url}") if r.url == url else None)
    page.locator("#supplier-form button.s-supnew-save").click()
    alert = page.locator(".nav-alert")
    alert.wait_for()
    assert "502" in alert.text_content()
    page.wait_for_timeout(500)
    assert requests == [f"POST {url}"], requests  # no silent GET, no second POST
    assert same_document(page) and page.url == url
    assert page.locator("#supplier-form button.s-supnew-save").is_disabled()
    box = alert.bounding_box()
    assert box and box["width"] <= 390 and alert.locator("button").bounding_box()["height"] >= 44

    # the banner's button loads the page again (a GET), fresh
    with page.expect_navigation():
        alert.locator("button").click()
    assert not same_document(page)
    page.unroute(url)

    page.route(
        url, lambda route: route.abort() if route.request.method == "POST" else route.continue_()
    )
    mark(page)
    page.fill("#supplier-form input[name='name']", "never saved either")
    page.locator("#supplier-form button.s-supnew-save").click()
    page.locator(".nav-alert").wait_for()
    assert same_document(page)
    assert page.locator("#supplier-form button.s-supnew-save").is_disabled()


def test_returns_pages_change_in_place(make_page, e2e_base_url) -> None:
    """plan-012: Sales -> Returns -> New return -> back, the chips and Find, all without a
    reload; returns.css comes with the portal base."""
    page = make_page(1280)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    mark(page)
    click_menu(page, "/portal/returns/")
    page.wait_for_url("**/portal/returns/")
    settled(page)
    assert same_document(page), "the browser reloaded the page"
    assert "/static/portal/css/returns.css" in head_sheets(page)
    with page_change(page):
        page.locator("#r-stats a.is-all").click()
    with page_change(page):
        page.locator(".r-newbtn").click()
    assert page.url.endswith("/portal/returns/new/")
    with page.expect_response("**/portal/returns/new/lines/**"):
        page.fill("#r-order-number", "NR-2000-999999")
        page.locator(".r-findrow button").click()
    expect(page.locator("#r-order")).to_contain_text("No delivered order with this number")
    with page_change(page):
        page.locator(".r-new .p-back").click()
    assert "/portal/returns/?status=all" in page.url  # back.js: where the user came from
    assert same_document(page)
    assert not errors, errors
