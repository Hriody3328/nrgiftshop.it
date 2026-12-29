"""Product editor (owner 2026-12-28: one modern layout) at 360, 390, 768 and 1280 px.

1. Products list -> edit page without a reload (D0011); one layout: no Page / Form switch.
2. No section chips; the page keeps one column of cards on phones.
3. Typing shows the save bar; Discard puts the typed value back and hides the bar.
4. With unsaved changes, a portal link asks first (dismissed: the page stays).
5. The Online switch flips the product and back (restored at the end), or, when the product
   cannot go online, says why under the switch.
6. Variants in dialogs: a new product gets an option from the "Add an option" dialog, the missing
   combinations are created with one button, a variant opens in the dialog (no page change), a bad
   price stays in the dialog with its error, a good one closes it and the list shows the new price;
   the option dialog saves a new value with its one Save button. The product is deleted at the end.

Run like the other portal e2e files (`-m mobile`, E2E_BASE_URL, owner credentials).
"""

import contextlib
import re
import time
from collections.abc import Iterator

import pytest
from editor import italian_tab
from playwright.sync_api import Browser, BrowserContext, Error, Page, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _login_as_owner, _watch_console, limits

pytestmark = pytest.mark.mobile

HEIGHT = 800


@pytest.fixture
def new_page(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
            reduced_motion="reduce",
        )
        contexts.append(context)
        return context.new_page()

    yield _make
    for context in contexts:
        context.close()


def _open_first_product(page: Page, base: str) -> None:
    page.goto(f"{base}/portal/products/?view=table", wait_until="networkidle")
    page.evaluate("window.__spa = 1")
    link = page.locator("a.p-rowlink").first
    with page_change(page):
        link.click()
    assert page.evaluate("window.__spa") == 1, "the edit page was a full reload (D0011)"
    expect(page.locator("[data-pe]")).to_be_visible()


@pytest.mark.parametrize("width", WIDTHS)
def test_editor_layout_save_bar_and_discard(
    new_page, e2e_base_url: str, owner_credentials, width: int
) -> None:
    page = new_page(width)
    errors = _watch_console(page)
    _login_as_owner(page, e2e_base_url, *owner_credentials)
    _open_first_product(page, e2e_base_url)

    assert page.locator(".p-layoutseg").count() == 0
    assert page.locator("button[type='submit'][form='product-form']").count() == 1
    problems = page.evaluate(CHECK_JS, limits(width, portal=True))
    assert not problems, f"@ {width}px:\n  " + "\n  ".join(problems)

    assert page.locator(".pe-nav").count() == 0  # no section chips (owner 2026-12-28)

    # save bar: hidden, then shown after typing; Discard restores the value
    bar = page.locator(".pe-savebar")
    expect(bar).to_be_hidden()
    italian_tab(page)
    name = page.locator("#id_name_it")
    original = name.input_value()
    name.fill(original + " E2E")
    expect(bar).to_be_visible()
    page.locator("[data-pe-discard]").click()
    expect(bar).to_be_hidden()
    assert name.input_value() == original

    # unsaved changes: leaving asks first; dismissing keeps the page and the typed text
    name.fill(original + " E2E")
    page.once("dialog", lambda d: d.dismiss())
    page.locator(".pe-head .p-back").click()
    page.wait_for_timeout(600)
    assert "/portal/products/" in page.url and page.locator("[data-pe]").count() == 1
    assert name.input_value() == original + " E2E"
    page.locator("[data-pe-discard]").click()
    assert not errors, errors


def test_online_switch_flips_and_comes_back(new_page, e2e_base_url: str, owner_credentials) -> None:
    page = new_page(390)
    errors = _watch_console(page)
    _login_as_owner(page, e2e_base_url, *owner_credentials)
    _open_first_product(page, e2e_base_url)
    switch = page.locator("#panel-status .pe-switch")
    before = switch.get_attribute("aria-checked")
    switch.click()
    page.wait_for_timeout(800)
    after = page.locator("#panel-status .pe-switch").get_attribute("aria-checked")
    if after == before:  # refused: the reasons open under the switch
        assert before == "false"
        expect(page.locator("#panel-status .pe-blockers-pop")).to_be_visible()
    else:
        page.locator("#panel-status .pe-switch").click()  # put it back
        expect(page.locator("#panel-status .pe-switch")).to_have_attribute("aria-checked", before)
    assert not errors, errors


def test_variants_in_dialogs(new_page, e2e_base_url: str, owner_credentials) -> None:
    page = new_page(390)
    errors = _watch_console(page)
    _login_as_owner(page, e2e_base_url, *owner_credentials)
    name = f"E2E Tazza {int(time.time())}"
    page.goto(f"{e2e_base_url}/portal/products/new/", wait_until="networkidle")
    italian_tab(page)
    page.fill("#id_name_it", name)
    page.select_option("#id_category", index=1)
    page.fill("#id_price", "12,00")
    page.locator("label.p-chipitem:has(input[name='returnable'][value='1'])").click()
    with page_change(page):
        page.locator("button[type='submit'][form='product-form']").click()
    match = re.search(r"/portal/products/(\d+)/", page.url)
    assert match, page.url
    product_id = match.group(1)
    try:
        # option from its dialog
        page.locator("#panel-variants [data-pe-open='pv-dlg-new']").first.click()
        page.wait_for_selector("#pv-dlg-new[open] #no-it")
        page.fill("#no-it", "Colore")
        page.fill("#no-values", "Rosso=Red, Blu=Blue")  # the comma makes the rows
        page.locator("#pv-dlg-new button[type='submit']").click()
        expect(page.locator("#panel-variants .pv-missing")).to_contain_text("1 combination")
        expect(page.locator("dialog[open]")).to_have_count(0)
        page.locator("#panel-variants .pv-missing button").click()
        expect(page.locator("#panel-variants .pv-row")).to_have_count(2)

        # a variant in the dialog: no page change, bad price stays, good price closes
        page.evaluate("window.__spa = 1")
        url_before = page.url
        page.locator(".pv-main", has_text="Blu").click()
        page.wait_for_selector("#pe-modal[open] #vm_price")
        assert page.url == url_before
        page.fill("#vm_price", "1.2.3")
        page.locator("#pe-modal button.btn-primary").click()
        page.wait_for_selector("#pe-modal[open] .err")
        page.fill("#vm_price", "14,00")
        page.locator("#pe-modal button.btn-primary").click()
        expect(page.locator("#pe-modal")).not_to_have_attribute("open", "")
        expect(page.locator(".pv-row", has_text="Blu")).to_contain_text("€14.00")
        assert page.evaluate("window.__spa") == 1
        expect(page.locator("html.pe-lock")).to_have_count(0)  # settled: the page scrolls

        # new variant: the IT | EN switch shows the option names in English
        page.locator("a.pv-addvar").click()
        new_form = page.locator("#pe-modal[open] form[data-lang-scope]")
        first = new_form.locator(".vm-pick").first
        expect(first).to_have_text("Red")
        new_form.locator("[data-lang-set='it']").click()
        expect(first).to_have_text("Rosso")
        new_form.locator("[data-lang-set='en']").click()
        expect(first).to_have_text("Red")
        # both combinations exist: the chips are dimmed and a note says so
        expect(new_form.locator(".vm-pick.is-taken")).to_have_count(2)
        expect(new_form.locator(".vm-taken")).to_contain_text("Every choice has a variant")
        problems = page.evaluate(CHECK_JS, limits(390, portal=True))
        assert not problems, problems
        new_form.locator(".pe-dlg-foot [data-pe-close]").click()

        # the option dialog: used values are locked, one Save stores the new value
        page.locator(".pv-edit").first.click()
        dialog = page.locator("dialog.pe-dlg[open]")
        expect(dialog.locator(".pv-lock")).to_have_count(2)
        expect(dialog.locator("[data-pv-locknote]")).to_be_hidden()
        dialog.locator(".pv-lock").last.click()
        expect(dialog.locator("[data-pv-locknote]")).to_contain_text("Blue is used by a variant")
        problems = page.evaluate(CHECK_JS, limits(390, portal=True))
        assert not problems, problems
        # a colleague adds a value; a refused save shows it, so the next one does not remove it
        added = page.evaluate(
            """async () => {
              const form = document.querySelector("dialog.pe-dlg[open] form");
              const body = new FormData();
              const token = form.querySelector("[name=csrfmiddlewaretoken]").value;
              Object.entries({csrfmiddlewaretoken: token, op: "add_value", value_it: "Viola"})
                .forEach(([k, v]) => body.append(k, v));
              return (await fetch(form.action, {method: "POST", body})).ok;
            }"""
        )
        assert added
        rows = dialog.locator(".pv-values > li")
        dialog.locator("[data-pv-more]").click()
        rows.last.locator("[name='value_it']").fill("Rosso")
        dialog.locator("button[type='submit'].btn-primary").click()
        expect(rows).to_have_count(4)  # Rosso, Blu, Rosso again as typed, Viola
        expect(rows.nth(3).locator("[name='value_it']")).to_have_value("Viola")
        rows.nth(3).locator("[data-pv-drop]").click()
        rows.nth(2).locator("[data-pv-drop]").click()
        dialog.locator(".pv-sug", has_text="Green").click()
        expect(dialog.locator(".pv-values > li")).to_have_count(3)
        dialog.locator("button[type='submit'].btn-primary").click()
        expect(page.locator("dialog[open]")).to_have_count(0)
        expect(page.locator("#panel-variants .pv-chips")).to_contain_text("Green")
        expect(page.locator("#panel-variants .pv-missing")).to_contain_text("1 combination")
        problems = page.evaluate(CHECK_JS, limits(390, portal=True))
        assert not problems, problems

        # a variant is deleted from its dialog; its value can go then
        page.locator(".pv-main", has_text="Blu").click()
        page.wait_for_selector("#pe-modal[open] #vm_price")
        problems = page.evaluate(CHECK_JS, limits(390, portal=True))
        assert not problems, problems
        page.once("dialog", lambda d: d.accept())
        page.locator("#pe-modal .pv-del").click()
        expect(page.locator("#panel-variants .pv-row")).to_have_count(1)
        expect(page.locator("dialog[open]")).to_have_count(0)
        page.locator(".pv-edit").first.click()
        expect(page.locator("dialog.pe-dlg[open] .pv-lock")).to_have_count(1)
        page.locator("dialog.pe-dlg[open] .pe-dlg-foot [data-pe-close]").click()
    finally:
        page.goto(f"{e2e_base_url}/portal/products/{product_id}/delete/", wait_until="networkidle")
        boxes = page.locator("form[action$='/delete/'] input[type='checkbox']")
        for i in range(boxes.count()):
            boxes.nth(i).check(force=True)
        with page_change(page):
            page.locator("button.btn-danger").click()
    assert not [e for e in errors if "422" not in e], errors


def test_history_prices_and_delete_open_in_the_dialog(
    new_page, e2e_base_url: str, owner_credentials
) -> None:
    """Owner 2026-12-29: the entries of the product's menu open over the page, not as pages."""
    page = new_page(390)
    errors = _watch_console(page)
    _login_as_owner(page, e2e_base_url, *owner_credentials)
    name = f"E2E Storia {int(time.time())}"
    page.goto(f"{e2e_base_url}/portal/products/new/", wait_until="networkidle")
    italian_tab(page)
    page.fill("#id_name_it", name)
    page.select_option("#id_category", index=1)
    page.fill("#id_price", "12,00")
    page.locator("label.p-chipitem:has(input[name='returnable'][value='1'])").click()
    with page_change(page):
        page.locator("button[type='submit'][form='product-form']").click()
    page.evaluate("window.__spa = 1")
    url_before = page.url
    dialog = page.locator("#pe-modal[open]")

    def choose(label: str) -> None:
        page.locator(".pe-menu summary").click()
        page.locator(".pe-menu .p-menu-list a").get_by_text(label, exact=True).click()

    choose("History")
    expect(dialog).to_contain_text("Product created")
    problems = page.evaluate(CHECK_JS, limits(390, portal=True))
    assert not problems, problems
    dialog.locator(".ph-chips a", has_text="Prices").click()
    expect(dialog.locator(".ph-chips .is-on")).to_have_text("Prices")
    expect(dialog).to_contain_text("€12.00")
    expect(dialog).not_to_contain_text("Product created")
    dialog.locator(".pe-dlg-x").click()

    choose("Price changes")
    expect(dialog).to_contain_text("€12.00")
    dialog.locator(".pe-dlg-foot [data-pe-close]").click()
    assert page.url == url_before

    # closed while it loads: the late answer does not open it again
    held: list = []
    page.route("**/history/?modal=1", lambda route: held.append(route))
    choose("History")
    expect(dialog).to_contain_text("Loading")
    dialog.press("Escape")
    expect(dialog).to_have_count(0)
    page.unroute("**/history/?modal=1")
    for route in held:
        with contextlib.suppress(Error):  # the page dropped the request
            route.continue_()
    page.wait_for_timeout(700)
    expect(dialog).to_have_count(0)

    choose("Delete")
    expect(dialog).to_contain_text(name)
    dialog.locator(".btn-danger").click()
    page.wait_for_url(re.compile(r"/portal/products/$"))
    expect(page.locator("body")).to_contain_text("Product deleted.")
    # the list came with its own stylesheet, not only the editor's
    expect(page.locator("head link[href*='portal/stock']")).to_have_count(1)
    assert page.evaluate("window.__spa") == 1
    expect(page.locator("html.pe-lock")).to_have_count(0)  # settled: the page scrolls
    # htmx logs the request dropped on Escape above, nothing else may be there
    dropped = ["console.error: htmx:afterRequest", "console.error: htmx:sendAbort"]
    assert errors in ([], dropped), errors
