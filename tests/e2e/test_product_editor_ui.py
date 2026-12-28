"""Product editor (owner 2026-12-28: one modern layout) at 360, 390, 768 and 1280 px.

1. Products list -> edit page without a reload (D0011); one layout: no Page / Form switch.
2. Section chips take the page to the card under the sticky chips, and light the chip.
3. Typing shows the save bar; Discard puts the typed value back and hides the bar.
4. With unsaved changes, a portal link asks first (dismissed: the page stays).
5. The Online switch flips the product and back (restored at the end), or, when the product
   cannot go online, says why under the switch.
6. Variants in dialogs: a new product gets an option from the "Add an option" dialog, the missing
   combinations are created with one button, a variant opens in the dialog (no page change), a bad
   price stays in the dialog with its error, a good one closes it and the list shows the new price;
   the option dialog stays open while values are added. The product is deleted at the end.

Run like the other portal e2e files (`-m mobile`, E2E_BASE_URL, owner credentials).
"""

import re
import time
from collections.abc import Iterator

import pytest
from editor import italian_tab
from playwright.sync_api import Browser, BrowserContext, Page, expect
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
            reduced_motion="reduce",  # chip jumps land at once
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
def test_editor_layout_chips_save_bar_and_discard(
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

    # chips: the card lands just under the stuck chips
    for section in ("pe-price", "pe-text", "pe-details"):
        page.locator(f".pe-nav a[href='#{section}']").click()
        page.wait_for_timeout(250)
        top, nav_bottom, lit = page.evaluate(
            """id => [document.getElementById(id).getBoundingClientRect().top,
                      document.querySelector('.pe-nav').getBoundingClientRect().bottom,
                      document.querySelector('.pe-nav a.on')?.getAttribute('href')]""",
            section,
        )
        at_end = page.evaluate(
            "() => Math.ceil(scrollY + innerHeight) >= document.documentElement.scrollHeight - 1"
        )
        assert top >= nav_bottom - 1, (section, top, nav_bottom)  # never under the chips
        assert at_end or top <= nav_bottom + 24, (section, top, nav_bottom)
        assert lit == f"#{section}"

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
    page.locator(".pe-back").click()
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
        page.fill("#no-values", "Rosso=Red, Blu=Blue")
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
        page.locator("#pe-modal button[type='submit']").click()
        page.wait_for_selector("#pe-modal[open] .err")
        page.fill("#vm_price", "14,00")
        page.locator("#pe-modal button[type='submit']").click()
        expect(page.locator("#pe-modal")).not_to_have_attribute("open", "")
        expect(page.locator(".pv-row", has_text="Blu")).to_contain_text("€14.00")
        assert page.evaluate("window.__spa") == 1
        assert not page.evaluate("document.documentElement.classList.contains('pe-lock')")

        # new variant: the IT | EN switch shows the option names in English
        page.locator("a.pv-addvar").click()
        new_form = page.locator("#pe-modal[open] form[data-lang-scope]")
        expect(new_form.locator("label[for='vm_value1']")).to_have_text("Colore")
        new_form.locator("[data-lang-set='en']").click()
        expect(new_form.locator("label[for='vm_value1']")).to_have_text("Colore")  # no EN name
        expect(new_form.locator("#vm_value1 option").first).to_have_text("Red")
        new_form.locator(".pe-dlg-foot [data-pe-close]").click()

        # the option dialog stays open while a value is added
        page.locator(".pv-edit").first.click()
        dialog = page.locator("dialog.pe-dlg[open]")
        dialog.locator(".pv-value-new input[name='value_it']").fill("Verde")
        dialog.locator(".pv-value-new button[type='submit']").click()
        expect(page.locator("dialog.pe-dlg[open] .pv-value")).to_have_count(3)

        page.locator("dialog.pe-dlg[open] .pe-dlg-foot [data-pe-close]").click()
        expect(page.locator("#panel-variants .pv-missing")).to_contain_text("1 combination")
        problems = page.evaluate(CHECK_JS, limits(390, portal=True))
        assert not problems, problems
    finally:
        page.goto(f"{e2e_base_url}/portal/products/{product_id}/delete/", wait_until="networkidle")
        boxes = page.locator("form[action$='/delete/'] input[type='checkbox']")
        for i in range(boxes.count()):
            boxes.nth(i).check(force=True)
        with page_change(page):
            page.locator("button.btn-danger").click()
    assert not [e for e in errors if "422" not in e], errors
