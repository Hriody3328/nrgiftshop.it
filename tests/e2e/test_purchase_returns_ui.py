# ruff: noqa: F811  (the `owner` fixture is imported from test_stock_ui)
"""Purchase returns (plan-021 R4a) in a real browser at 360 / 390 / 768 / 1280 px.

The pages `/portal/purchase-returns/` (list), `new/` (the purchase form's design: supplier, then
Add product opens a sheet that lists that supplier's purchase lots with their rates, a line is one
lot with a read-only rate and a quantity stepper capped by the lot), `<id>/` (detail) and
`<id>/void/`. The flow: return 2 pcs of a lot -> stock goes down by 2 and the supplier has credit
-> a new purchase of the supplier uses it -> void the return -> stock is back, the purchase owes
again, the credit is gone. Every page is also checked for horizontal scroll, tap targets and
console errors, and entered by a boosted click (no reload, `window.__spa`, D0011).

Every test seeds its own `ZZE2E<ms>` products and supplier with purchases (through the services,
on the e2e database) and retires them afterwards. Run e2e files one after another, never two at
once (the stamps collide). Needs the e2e server (see conftest.py):

    E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python -m pytest \\
      tests/e2e/test_purchase_returns_ui.py -m mobile -q -p no:randomly
"""

import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _watch_console, limits

# fixtures and seeding helpers of the stock e2e file (same folder)
from test_stock_ui import (  # noqa: F401
    _available,
    _only_real_errors,
    _orm,
    _pick,
    _stamp,
    _tap,
    _tap_el,
    new_page,
    owner,
    pick_supplier,
    retire_products,
    retire_suppliers,
    seed_products,
)

pytestmark = pytest.mark.mobile

ROSA_QTY, ROSA_RATE = 6, "4.00"
VASO_QTY, VASO_RATE = 4, "5.00"


def seed_returnable(stamp: str, rosa_variant: int, blu_variant: int, *, make_return: bool) -> dict:
    """A supplier with two purchases (6 Rosa at 4.00, 4 Vaso Blu at 5.00). With `make_return`, 2
    Rosa are returned already (credit 8.00)."""
    placed = (
        """
        from apps.stock.models import StockLot
        from apps.stock.services.returns import ReturnLineInput, receive_return
        lot = StockLot.objects.get(purchase_line__purchase_id=ids[0])
        ret, _ = receive_return(
            actor=owner, entry_key=uuid4(), supplier_id=s.pk, date=timezone.localdate(),
            credit_ref="E2E-CN", lines=[ReturnLineInput(lot.pk, 2, lot.unit_cost)])
        ret_id, ret_number = ret.pk, ret.number
        """
        if make_return
        else "ret_id, ret_number = None, None"
    )
    return _orm(f"""
        from apps.stock.models import Purchase
        s = suppliers.create_supplier(actor=owner, name="{stamp} Fornitore")
        ids = []
        for variant, qty, cost in (({rosa_variant}, {ROSA_QTY}, "{ROSA_RATE}"),
                                   ({blu_variant}, {VASO_QTY}, "{VASO_RATE}")):
            p, _ = purchases.receive_purchase(
                actor=owner, entry_key=uuid4(), supplier_id=s.pk, date=timezone.localdate(),
                invoice_ref="E2E-" + uuid4().hex[:6],
                lines=[purchases.LineInput(variant, qty, Decimal(cost))])
            ids.append(p.pk)
        {placed}
        numbers = [Purchase.objects.get(pk=i).number for i in ids]
        print(json.dumps({{"supplier": s.pk, "purchases": ids, "numbers": numbers,
                           "ret": ret_id, "ret_number": ret_number}}))
    """)


@pytest.fixture
def ret_data() -> Iterator[dict[str, Any]]:
    """Purchases only: the test makes the return itself."""
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data.update(
        seed_returnable(stamp, data["rosa_variant"], data["vaso_variants"][1], make_return=False)
    )
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


@pytest.fixture(scope="module")
def layout_data() -> Iterator[dict[str, Any]]:
    """One set for the layout matrix: purchases and one return (2 Rosa, credit 8.00)."""
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data.update(
        seed_returnable(stamp, data["rosa_variant"], data["vaso_variants"][1], make_return=True)
    )
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


# ---- helpers ---------------------------------------------------------------------------


def _toasts(page: Page) -> str:
    return " | ".join(page.locator(".p-toast-text").all_inner_texts())


def _problems(page: Page, width: int, errors: list[str]) -> list[str]:
    return page.evaluate(CHECK_JS, limits(width, portal=True)) + _only_real_errors(errors)


def _login_ok(page: Page) -> None:
    assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"


def _mark(page: Page) -> None:
    page.evaluate("() => { window.__spa = 1; }")


def _same_document(page: Page, what: str) -> None:
    assert page.evaluate("() => window.__spa === 1"), f"{what} reloaded the page"


def _pills(page: Page) -> str:
    return " ".join(page.locator(".s-supbar-pills").inner_text().split())


def _open_sheet_for(page: Page, supplier: str) -> None:
    pick_supplier(page, supplier)
    _tap(page, "[data-pfind-open]")
    expect(page.locator("#pfind")).to_be_visible()


# ---- layout of every page at every width -----------------------------------------------

LAYOUT_PAGES = ["LIST", "NEW", "NEW_CHOSEN", "DETAIL", "VOID"]


def _resolve(key: str, d: dict[str, Any]) -> str:
    return {
        "LIST": f"/portal/purchase-returns/?q={d['stamp']}",
        "NEW": "/portal/purchase-returns/new/",
        "NEW_CHOSEN": f"/portal/purchase-returns/new/?supplier={d['supplier']}",
        "DETAIL": f"/portal/purchase-returns/{d['ret']}/",
        "VOID": f"/portal/purchase-returns/{d['ret']}/void/",
    }[key]


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("key", LAYOUT_PAGES)
def test_return_pages_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, layout_data, key: str, width: int
) -> None:
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    target = _resolve(key, layout_data)
    response = page.goto(f"{e2e_base_url}{target}", wait_until="networkidle")
    assert response is not None and response.status == 200, f"{target}: {response}"
    page.screenshot(path=str(screenshot_dir / f"pret-{key.lower()}-{width}.png"))
    problems = _problems(page, width, errors)
    assert not problems, f"{target} @ {width}px:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("width", WIDTHS)
def test_return_sheet_lists_lots_with_rates_and_a_line_has_no_scroll(
    owner, e2e_base_url: str, screenshot_dir: Path, layout_data, width: int
) -> None:
    page = owner(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/purchase-returns/new/", wait_until="networkidle")
    # no supplier yet: the sheet asks for one
    _tap(page, "[data-pfind-open]")
    assert "Choose the supplier first" in page.locator("#pfind-results").inner_text()
    page.keyboard.press("Escape")
    expect(page.locator("#pfind")).to_be_hidden()

    _open_sheet_for(page, f"{layout_data['stamp']} Fornitore")
    lots = page.locator("#pfind-results .s-lotbtn")
    expect(lots).to_have_count(2)  # one lot of Rosa, one of Vaso Blu
    text = " ".join(page.locator("#pfind-results").inner_text().split())
    assert "€4.00" in text and "€5.00" in text, text
    assert f"{ROSA_QTY - 2} in stock" in text and f"{VASO_QTY} in stock" in text, text
    assert layout_data["numbers"][0] in text and layout_data["numbers"][1] in text, text
    for i in range(2):
        assert lots.nth(i).bounding_box()["height"] >= 44
    page.screenshot(path=str(screenshot_dir / f"pret-sheet-{width}.png"))
    problems = _problems(page, width, errors)
    assert not problems, f"return sheet @ {width}px:\n  " + "\n  ".join(problems)

    # a search narrows it; a tap adds the line and closes the sheet
    page.fill("[data-pfind-input]", f"{layout_data['stamp']} Vaso")
    expect(lots).to_have_count(1)
    _tap_el(page, lots.first)
    expect(page.locator("#pfind")).to_be_hidden()
    line = page.locator("#pl-lines [data-line]")
    expect(line).to_have_count(1)
    page.screenshot(path=str(screenshot_dir / f"pret-line-{width}.png"))
    problems = _problems(page, width, errors)
    assert not problems, f"return form with a line @ {width}px:\n  " + "\n  ".join(problems)


# ---- the whole flow --------------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_return_two_pieces_uses_credit_on_the_next_purchase_then_void(
    owner, e2e_base_url: str, screenshot_dir: Path, ret_data, width: int
) -> None:
    sid, stamp = ret_data["supplier"], ret_data["stamp"]
    rosa_v = ret_data["rosa_variant"]
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    before = _available(page, e2e_base_url, rosa_v)
    assert before >= ROSA_QTY

    # the form: opened on a direct load, then the supplier and the lot
    page.goto(f"{e2e_base_url}/portal/purchase-returns/new/", wait_until="networkidle")
    _mark(page)
    _open_sheet_for(page, f"{stamp} Fornitore")
    page.fill("[data-pfind-input]", f"{stamp} Ros")
    lots = page.locator("#pfind-results .s-lotbtn")
    expect(lots).to_have_count(1)
    _tap_el(page, lots.first)
    line = page.locator("#pl-lines [data-line]")
    expect(line).to_have_count(1)
    expect(line.locator("[data-qty]")).to_be_focused()

    # the rate is read-only; the stepper stops at the lot (6)
    expect(line.locator("[data-rate]")).to_have_attribute("readonly", "")
    expect(line.locator("[data-rate]")).to_have_value(ROSA_RATE)
    line.locator("[data-qty]").fill("99")
    line.locator("[data-qty]").press("Tab")
    expect(line.locator("[data-qty]")).to_have_value(str(ROSA_QTY))
    line.locator("[data-qty]").fill("2")
    expect(page.locator("[data-grand-total]")).to_have_text("€8.00")
    expect(page.locator("[data-head-total]")).to_have_text("€8.00")
    expect(page.locator("[data-credit-total]")).to_have_attribute("placeholder", "8.00")

    # the same lot twice adds no second line; Enter on the quantity opens the sheet
    _tap(page, "[data-pfind-open]")
    page.fill("[data-pfind-input]", f"{stamp} Ros")
    expect(lots).to_have_count(1)
    _tap_el(page, lots.first)
    expect(line).to_have_count(1)
    line.locator("[data-qty]").press("Enter")
    expect(page.locator("#pfind")).to_be_visible()
    page.keyboard.press("Escape")

    # a typed credit total far above the lines is flagged; clear it again
    page.fill("[data-credit-total]", "20")
    expect(page.locator("[data-credit-warn]")).to_be_visible()
    page.fill("[data-credit-total]", "")
    expect(page.locator("[data-credit-warn]")).to_be_hidden()

    # another supplier clears the lines (their lots belong to this one); the dropdown loads the
    # suppliers from the server, so take another one from its opened list
    mine = f"{stamp} Fornitore"
    _tap_el(page, page.locator(".s-supplier .p-combo-input"))
    rows = page.locator(".s-supplier .p-combo-opt")
    expect(rows.nth(1)).to_be_visible()
    others = [n.strip() for n in rows.all_inner_texts()[1:] if n.strip() != mine]
    page.keyboard.press("Escape")
    if others:
        pick_supplier(page, others[0])
        expect(line).to_have_count(0)
        pick_supplier(page, mine)
        _tap(page, "[data-pfind-open]")
        page.fill("[data-pfind-input]", f"{stamp} Ros")
        expect(lots).to_have_count(1)
        _tap_el(page, lots.first)
        line.locator("[data-qty]").fill("2")
    page.fill("#id_credit_ref", "CN-E2E")
    page.screenshot(path=str(screenshot_dir / f"pret-form-{width}.png"))
    problems = _problems(page, width, errors)
    assert not problems, f"filled return form @ {width}px:\n  " + "\n  ".join(problems)

    with page_change(page):
        _tap(page, "button.s-save")
    _same_document(page, "saving the return")
    assert re.search(r"/portal/purchase-returns/\d+/$", page.url), page.url
    ret_id = int(page.url.rstrip("/").rsplit("/", 1)[1])
    assert "Saved RET-" in _toasts(page), _toasts(page)
    body = " ".join(page.locator("body").inner_text().split())
    assert "CN-E2E" in body and "€8.00" in body and "2 pcs" in body, body
    page.screenshot(path=str(screenshot_dir / f"pret-detail-{width}.png"))
    problems = _problems(page, width, errors)
    assert not problems, f"return detail @ {width}px:\n  " + "\n  ".join(problems)

    # stock went down by 2, the supplier has credit 8.00
    assert _available(page, e2e_base_url, rosa_v) == before - 2
    page.goto(f"{e2e_base_url}/portal/suppliers/{sid}/", wait_until="networkidle")
    assert "Credit €8.00" in _pills(page), _pills(page)

    # a new purchase of this supplier uses the credit
    page.goto(f"{e2e_base_url}/portal/purchases/new/", wait_until="networkidle")
    _pick(page, f"{stamp} Ros", f"{stamp} Rosa")
    new_line = page.locator("#pl-lines [data-line]").first
    new_line.locator("[data-qty]").fill("1")
    new_line.locator("[data-rate]").fill("5")
    pick_supplier(page, f"{stamp} Fornitore")
    expect(page.locator("#supplier-credit .s-credit-note")).to_contain_text(
        "Supplier credit €8.00 will be used"
    )
    _tap(page, "button.s-save")
    page.wait_for_url(re.compile(r"/portal/purchases/\d+/$"))
    page.wait_for_load_state("networkidle")
    assert "Credit €5.00 used" in _toasts(page), _toasts(page)
    new_purchase = re.search(r"/portal/purchases/(\d+)/$", page.url).group(1)

    # the return page says where the credit went and what is left
    page.goto(f"{e2e_base_url}/portal/purchase-returns/{ret_id}/", wait_until="networkidle")
    credit_box = " ".join(page.locator("section.s-paybox").inner_text().split())
    assert "Credit used on" in credit_box and "€3.00" in credit_box, credit_box

    # void it: the void page lists the purchase that owes again; the reason is required
    _mark(page)
    with page_change(page):
        _tap(page, "a.s-danger[href$='/void/']")
    _same_document(page, "the void link")
    consq = " ".join(page.locator("ul.s-consq").first.inner_text().split())
    assert "2 pcs back in" in consq, consq
    owes = page.locator("ul.s-consq").nth(1)
    expect(owes.locator(f"a[href$='/portal/purchases/{new_purchase}/']")).to_have_count(1)
    assert "€5.00" in owes.inner_text()
    page.screenshot(path=str(screenshot_dir / f"pret-void-{width}.png"))
    with page_change(page):
        _tap(page, "button.btn-danger")
    assert page.locator("[name='reason']").count() == 1  # refused: no reason, same page
    assert page.url.endswith("/void/"), page.url
    page.fill("[name='reason']", "Entered by mistake")
    with page_change(page):
        _tap(page, "button.btn-danger")
    _same_document(page, "voiding the return")
    assert "Return voided." in _toasts(page), _toasts(page)
    assert "1 purchase owes money again." in _toasts(page), _toasts(page)
    expect(page.locator(".p-pill.off").first).to_contain_text("Voided")
    assert page.locator("a[href$='/void/']").count() == 0
    problems = _problems(page, width, errors)
    assert not problems, f"voided return @ {width}px:\n  " + "\n  ".join(problems)

    # stock is back (+2) and the new purchase took 1; the credit is gone
    assert _available(page, e2e_base_url, rosa_v) == before + 1
    page.goto(f"{e2e_base_url}/portal/suppliers/{sid}/", wait_until="networkidle")
    pills = _pills(page)
    # return credit never settles old dues: the two seeded purchases stay open, plus the new 5.00
    due = Decimal(ROSA_QTY) * Decimal(ROSA_RATE) + Decimal(VASO_QTY) * Decimal(VASO_RATE) + 5
    assert "Credit" not in pills and f"Due €{due:.2f}" in pills, pills
    assert not _only_real_errors(errors), errors


# ---- entering the pages in place -------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_list_new_and_detail_are_entered_without_a_reload(
    owner, e2e_base_url: str, layout_data, width: int
) -> None:
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    page.goto(
        f"{e2e_base_url}/portal/purchase-returns/?q={layout_data['stamp']}",
        wait_until="networkidle",
    )
    _mark(page)
    row = page.locator("li.s-rrow")
    expect(row).to_have_count(1)
    assert layout_data["ret_number"] in row.inner_text()
    assert row.locator("a.s-link").bounding_box()["height"] >= 44

    with page_change(page):
        _tap(page, "li.s-rrow a.s-link")
    _same_document(page, "opening a return from the list")
    assert page.url.endswith(f"/portal/purchase-returns/{layout_data['ret']}/"), page.url
    expect(page.locator("section.s-paybox")).to_be_visible()
    with page_change(page):
        _tap(page, "a.p-back")
    _same_document(page, "the back arrow")
    assert "/portal/purchase-returns/" in page.url
    with page_change(page):
        _tap(page, "a.btn-primary[href$='/purchase-returns/new/']")
    _same_document(page, "New return")
    assert page.url.endswith("/purchase-returns/new/"), page.url
    # the page script works after a boosted entry: the sheet opens and asks for a supplier
    _tap(page, "[data-pfind-open]")
    expect(page.locator("#pfind")).to_be_visible()
    assert not _only_real_errors(errors), errors


def test_menu_item_opens_the_list_in_place(owner, e2e_base_url: str) -> None:
    page = owner(1280)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/stock/", wait_until="networkidle")
    _mark(page)
    link = page.locator("#p-side-nav a[href='/portal/purchase-returns/']")
    if not link.is_visible():
        group = page.locator("#p-side-nav .p-group").filter(has=link)
        group.locator(".p-ghead").click()
    with page_change(page):
        link.click()
    _same_document(page, "the menu item")
    assert page.url.endswith("/portal/purchase-returns/"), page.url
    expect(page.locator("h1.p-h1")).to_contain_text("Purchase returns")
    expect(link).to_have_attribute("aria-current", "page")
    assert not _only_real_errors(errors), errors
