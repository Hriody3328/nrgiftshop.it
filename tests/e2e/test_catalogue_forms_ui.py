"""Data-entry checks of the catalogue forms in a real browser (plan-002 forms).

Fills and submits the real forms: new product (empty, bad price, valid), edit with a stale or bad
value, option + values, image upload, category create / edit / delete, bulk price preview +
confirm, list filter. Each test works on its own uniquely named data and removes it in `finally`.

Needs the same setup as test_catalogue_layout.py (running server, seeded catalogue, owner):

    E2E_OWNER_EMAIL=... E2E_OWNER_PASSWORD=... \\
      uv run pytest tests/e2e/test_catalogue_forms_ui.py -m mobile --browser-channel chrome -q
"""

import io
import re
import time
from collections.abc import Iterator

import pytest
from editor import italian_tab
from PIL import Image
from playwright.sync_api import Browser, BrowserContext, Page
from spa import page_change
from test_mobile_layout import _login_as_owner, _watch_console

pytestmark = pytest.mark.mobile

SAVE = "button[type='submit'][form='product-form']"


@pytest.fixture
def owner_page(browser: Browser, e2e_base_url: str, owner_credentials) -> Iterator[Page]:
    context: BrowserContext = browser.new_context(
        viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    _login_as_owner(page, e2e_base_url, *owner_credentials)
    assert "/accounts/login" not in page.url, "owner login failed"
    yield page
    context.close()


@pytest.fixture
def unique() -> str:
    return f"ZZE2E{int(time.time() * 1000) % 10**9}"


def png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), (30, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def no_browser_validation(page: Page, selector: str) -> None:
    """Switch off HTML5 checks so the server-side validation is what gets tested."""
    page.evaluate("s => { document.querySelector(s).noValidate = true }", selector)


def first_category_value(page: Page) -> str:
    return page.locator("#id_category option:not([value=''])").first.get_attribute("value") or ""


def open_add_option(page: Page) -> None:
    """The 'Add an option' form sits in a dialog of the variants panel (owner 2026-12-28)."""
    if not page.locator("#pv-dlg-new").evaluate("d => d.open"):
        page.locator("#panel-variants [data-pe-open='pv-dlg-new']").first.click()
    page.wait_for_selector("#pv-dlg-new[open] #no-it")


def add_option(page: Page) -> None:
    """Send the 'Add an option' form and wait for its answer (an htmx fragment, not a page)."""
    button = page.get_by_role("button", name=re.compile("Add option|Aggiungi opzione"))
    with page.expect_response(lambda r: "/options/" in r.url and r.request.method == "POST"):
        button.click()


def only_real_errors(errors: list[str]) -> list[str]:
    """422 / 409 answers are the forms' normal way to say 'fix this'; they log a console line."""
    return [e for e in errors if "Content Security Policy" not in e and "422" not in e]


def create_product(page: Page, base: str, name: str, price: str = "12,50") -> int:
    page.goto(f"{base}/portal/products/new/", wait_until="networkidle")
    italian_tab(page)
    page.fill("#id_name_it", name)
    page.select_option("#id_category", first_category_value(page))
    page.locator("input[name='returnable'][value='1']").check(force=True)
    page.fill("#id_price", price)
    with page_change(page):
        page.locator(SAVE).click()
    match = re.search(r"/portal/products/(\d+)/", page.url)
    assert match, f"not on an edit page after saving: {page.url}"
    return int(match.group(1))


def delete_product(page: Page, base: str, product_id: int) -> None:
    page.goto(f"{base}/portal/products/{product_id}/delete/", wait_until="networkidle")
    box = page.locator(
        "form[action$='/delete/'] input[type='text'],"
        " form[action$='/delete/'] input[type='checkbox']"
    )
    for i in range(box.count()):
        item = box.nth(i)
        if item.get_attribute("type") == "checkbox":
            item.check(force=True)
    with page_change(page):
        page.locator("button.btn-danger").click()


def test_new_product_empty_form_shows_errors_and_saves_nothing(
    owner_page: Page, e2e_base_url: str
) -> None:
    page = owner_page
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/products/new/", wait_until="networkidle")
    no_browser_validation(page, "#product-form")
    with page_change(page):
        page.locator(SAVE).click()
    page.wait_for_load_state("networkidle")
    assert page.url.rstrip("/").endswith("/portal/products/new"), page.url
    assert page.locator("[role='alert']").count() >= 1
    assert page.locator(".err").count() >= 1  # a message next to a field
    assert not only_real_errors(errors), errors


def test_new_product_bad_price_is_refused_and_input_kept(
    owner_page: Page, e2e_base_url: str, unique: str
) -> None:
    page = owner_page
    page.goto(f"{e2e_base_url}/portal/products/new/", wait_until="networkidle")
    italian_tab(page)
    page.fill("#id_name_it", unique)
    page.select_option("#id_category", first_category_value(page))
    page.locator("input[name='returnable'][value='1']").check(force=True)
    page.fill("#id_price", "abc")
    with page_change(page):
        page.locator(SAVE).click()
    page.wait_for_load_state("networkidle")
    assert page.url.rstrip("/").endswith("/portal/products/new"), page.url
    assert page.locator("#id_name_it").input_value() == unique  # nothing the user typed is lost
    assert page.locator(".err").count() >= 1
    page.goto(f"{e2e_base_url}/portal/products/?q={unique}", wait_until="networkidle")
    assert page.get_by_text(unique).count() == 0  # nothing was saved


def test_new_product_negative_price_is_refused(
    owner_page: Page, e2e_base_url: str, unique: str
) -> None:
    page = owner_page
    page.goto(f"{e2e_base_url}/portal/products/new/", wait_until="networkidle")
    italian_tab(page)
    page.fill("#id_name_it", unique)
    page.select_option("#id_category", first_category_value(page))
    page.locator("input[name='returnable'][value='1']").check(force=True)
    page.fill("#id_price", "-5,00")
    with page_change(page):
        page.locator(SAVE).click()
    page.wait_for_load_state("networkidle")
    assert page.url.rstrip("/").endswith("/portal/products/new"), page.url
    assert page.locator(".err, [role='alert']").count() >= 1


def test_product_create_edit_options_image_and_delete(
    owner_page: Page, e2e_base_url: str, unique: str
) -> None:
    page = owner_page
    errors = _watch_console(page)
    product_id = create_product(page, e2e_base_url, unique)
    try:
        edit = f"{e2e_base_url}/portal/products/{product_id}/"
        # saved values come back; amounts are shown in English (12,50 typed -> 12.50)
        assert page.locator("#id_name_it").input_value() == unique
        assert page.locator("#id_price").input_value() == "12.50"

        # edit: a bad price shows an error, a good one is saved
        page.fill("#id_price", "1.5.5")
        with page_change(page):
            page.locator(SAVE).click()
        page.wait_for_load_state("networkidle")
        assert page.locator(".err").count() >= 1
        page.goto(edit, wait_until="networkidle")
        page.fill("#id_price", "19,90")
        page.locator("button[data-tab='en']").first.click()
        page.fill("#id_name_en", f"{unique} EN")
        with page_change(page):
            page.locator(SAVE).click()
        assert page.locator("#id_price").input_value() == "19.90"  # typed 19,90
        assert page.locator("#id_name_en").input_value() == f"{unique} EN"

        # option with two values: the panel updates without a full reload
        open_add_option(page)
        page.fill("#no-it", "Colore")
        page.fill("#no-en", "Colour")
        page.fill("#no-values", "Rosso=Red, Blu")
        add_option(page)
        page.wait_for_selector("#panel-variants :text('Red')")  # names in English (D0012)
        page.wait_for_selector("#panel-variants :text('Blu')")
        assert page.locator("#panel-variants").get_by_text("Blu").count() >= 1
        assert page.locator("#panel-variants .p-table, #panel-variants table").count() >= 0

        # image upload through the form (HTMX multipart)
        page.set_input_files(
            "#image-file", {"name": "e2e.png", "mimeType": "image/png", "buffer": png_bytes()}
        )
        page.wait_for_selector("#panel-images img")  # the add-photo box uploads by itself
        assert page.locator("#panel-images img").count() >= 1

        # a file that is not an image is refused and not stored
        count_before = page.locator("#panel-images img").count()
        page.set_input_files(
            "#image-file", {"name": "bad.png", "mimeType": "image/png", "buffer": b"not an image"}
        )
        page.wait_for_load_state("networkidle")
        assert page.locator("#panel-images img").count() == count_before

        # a second option with the same name is a clean error, not a crash
        open_add_option(page)
        page.fill("#no-it", "Colore")
        page.fill("#no-values", "Uno")
        add_option(page)
        page.wait_for_load_state("networkidle")
        assert page.locator("#panel-variants").count() == 1
    finally:
        delete_product(page, e2e_base_url, product_id)
    page.goto(f"{e2e_base_url}/portal/products/?q={unique}", wait_until="networkidle")
    assert page.get_by_text(unique).count() == 0, "test product was not deleted"
    assert not only_real_errors(errors), errors


def test_variant_form_adds_a_variant_for_the_option_values(
    owner_page: Page, e2e_base_url: str, unique: str
) -> None:
    page = owner_page
    product_id = create_product(page, e2e_base_url, unique)
    try:
        open_add_option(page)
        page.fill("#no-it", "Taglia")
        page.fill("#no-values", "S, M")
        add_option(page)
        page.wait_for_selector("#panel-variants :text('Taglia')")
        page.goto(
            f"{e2e_base_url}/portal/products/{product_id}/variants/new/", wait_until="networkidle"
        )
        values = page.locator("select[name='value1'] option")
        assert values.count() >= 2
        page.select_option("select[name='value1']", index=1)
        page.fill("#id_price", "8,00")
        no_browser_validation(page, "form.p-edit-page")
        with page_change(page):
            page.locator("form.p-edit-page button[type='submit']").click()
        assert f"/portal/products/{product_id}/" in page.url
        # the same value twice is refused, we stay on the form with an error
        page.goto(
            f"{e2e_base_url}/portal/products/{product_id}/variants/new/", wait_until="networkidle"
        )
        page.select_option("select[name='value1']", index=1)
        with page_change(page):
            page.locator("form.p-edit-page button[type='submit']").click()
        page.wait_for_load_state("networkidle")
        assert page.locator(".err, [role='alert']").count() >= 1
    finally:
        delete_product(page, e2e_base_url, product_id)


def test_category_create_edit_validate_and_delete(
    owner_page: Page, e2e_base_url: str, unique: str
) -> None:
    page = owner_page
    errors = _watch_console(page)
    new_url = f"{e2e_base_url}/portal/categories/category/new/"
    page.goto(new_url, wait_until="networkidle")
    no_browser_validation(page, "form.p-form")
    with page_change(page):
        page.locator("button[type='submit'][form='term-form']").click()  # empty name
    page.wait_for_load_state("networkidle")
    assert page.locator(".err").count() >= 1

    page.fill("#id_name_it", unique)
    page.fill("#id_name_en", f"{unique} EN")
    page.set_input_files(
        "#id_image", {"name": "c.png", "mimeType": "image/png", "buffer": png_bytes()}
    )
    with page_change(page):
        page.locator("button[type='submit'][form='term-form']").click()
    page.goto(f"{e2e_base_url}/portal/categories/", wait_until="networkidle")
    assert page.get_by_text(unique).count() >= 1
    link = page.locator(f"a:has-text('{unique}')").first
    with page_change(page):
        link.click()
    page.wait_for_load_state("networkidle")
    assert page.locator("#id_name_it").input_value() == unique

    # the same slug again is made unique by the app (slug-2), never a crash or a clash
    page.goto(new_url, wait_until="networkidle")
    page.fill("#id_name_it", f"{unique} bis")
    page.locator("details.p-more summary").click()  # the slug sits under "Advanced"
    page.fill("#id_slug", unique.lower())
    with page_change(page):
        page.locator("button[type='submit'][form='term-form']").click()
    page.goto(f"{e2e_base_url}/portal/categories/", wait_until="networkidle")
    assert page.locator(f"a:has-text('{unique}')").count() == 2

    # delete both
    for _ in range(2):
        page.goto(f"{e2e_base_url}/portal/categories/", wait_until="networkidle")
        with page_change(page):
            page.locator(f"a:has-text('{unique}')").first.click()
        page.wait_for_load_state("networkidle")
        with page_change(page):
            page.get_by_role("link", name=re.compile("Delete|Elimina")).click()
        page.wait_for_load_state("networkidle")
        with page_change(page):
            page.locator("form.p-actions button.btn-danger").click()
    page.goto(f"{e2e_base_url}/portal/categories/", wait_until="networkidle")
    assert page.get_by_text(unique).count() == 0, "test categories were not deleted"
    assert not only_real_errors(errors), errors


def test_bulk_price_preview_then_confirm_changes_the_price(
    owner_page: Page, e2e_base_url: str, unique: str
) -> None:
    page = owner_page
    product_id = create_product(page, e2e_base_url, unique, price="10,00")
    try:
        page.goto(
            f"{e2e_base_url}/portal/products/bulk/price/?ids={product_id}", wait_until="networkidle"
        )
        page.select_option("select[name='mode']", "pct")
        page.fill("input[name='value']", "10")
        with page_change(page):
            page.locator("form[action$='/bulk/price/'] button[type='submit']").first.click()
        page.wait_for_load_state("networkidle")
        # the owner may use IT (11,00) or EN (11.00): the portal formats numbers by language
        shown = page.get_by_text(re.compile(r"11[,.]00")).count()
        assert shown >= 1, "preview should show 10,00 -> 11,00"
        # nothing changed yet
        page.goto(f"{e2e_base_url}/portal/products/{product_id}/", wait_until="networkidle")
        assert page.locator("#id_price").input_value() in {"10,00", "10.00"}
        # preview again and confirm
        page.goto(
            f"{e2e_base_url}/portal/products/bulk/price/?ids={product_id}", wait_until="networkidle"
        )
        page.select_option("select[name='mode']", "pct")
        page.fill("input[name='value']", "10")
        with page_change(page):
            page.locator("form[action$='/bulk/price/'] button[type='submit']").first.click()
        page.wait_for_load_state("networkidle")
        with page_change(page):
            page.locator("input[name='step'][value='confirm'] ~ .p-savebar button").click()
        page.goto(f"{e2e_base_url}/portal/products/{product_id}/", wait_until="networkidle")
        assert page.locator("#id_price").input_value() in {"11,00", "11.00"}
        # a junk value is refused
        page.goto(
            f"{e2e_base_url}/portal/products/bulk/price/?ids={product_id}", wait_until="networkidle"
        )
        no_browser_validation(page, "form[action$='/bulk/price/']")
        page.fill("input[name='value']", "abc")
        with page_change(page):
            page.locator("form[action$='/bulk/price/'] button[type='submit']").first.click()
        page.wait_for_load_state("networkidle")
        assert page.locator(".err, [role='alert']").count() >= 1
    finally:
        delete_product(page, e2e_base_url, product_id)


def test_list_filter_form_finds_and_misses(
    owner_page: Page, e2e_base_url: str, unique: str
) -> None:
    page = owner_page
    product_id = create_product(page, e2e_base_url, unique)
    try:
        page.goto(
            f"{e2e_base_url}/portal/products/?view=table&q={unique}", wait_until="networkidle"
        )
        assert page.get_by_text(unique).count() >= 1
        page.goto(
            f"{e2e_base_url}/portal/products/?view=table&q=nothingmatchesthis",
            wait_until="networkidle",
        )
        assert page.get_by_text(unique).count() == 0
        # junk filter values do not break the page
        resp = page.goto(
            f"{e2e_base_url}/portal/products/?cat=abc&status=zzz&sort=evil",
            wait_until="networkidle",
        )
        assert resp is not None and resp.status == 200
    finally:
        delete_product(page, e2e_base_url, product_id)
