# ruff: noqa: F811  (the `owner` fixture is imported from test_stock_ui)
"""Supplier refunds and return credit (plan-021, R4b) in a real browser, 360 / 390 / 768 / 1280 px.

Pages: the supplier page (net credit pill, Record refund, New return, refunds and the return
credit in the history), `/suppliers/<id>/refund/`, the refund void page, the supplier ledger with
its return and refund rows, and the purchase page ("Returned: n pcs", the RET link). Every page is
checked for horizontal scroll, tap targets and console errors, and entered by a boosted click
(no reload, `window.__spa`, D0011).

Every test seeds its own `ZZE2E<ms>` product and supplier through the services (a purchase of 5 pcs
at 4.00, all 5 sent back: 20.00 of return credit) and retires them afterwards. Needs the e2e server
(see conftest.py):

    E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python -m pytest \\
      tests/e2e/test_supplier_refund_ui.py -m mobile -q -p no:randomly
"""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _watch_console, limits

# fixtures and seeding helpers of the stock e2e file (same folder)
from test_stock_ui import (  # noqa: F401
    _only_real_errors,
    _orm,
    _stamp,
    _tap,
    _tap_el,
    new_page,
    owner,
    retire_products,
    retire_suppliers,
    seed_products,
)

pytestmark = pytest.mark.mobile


def seed_credited_supplier(stamp: str, rosa_variant: int, *, refund: str | None = None) -> dict:
    """A supplier that bought 5 pcs at 4.00 (20.00) and sent all 5 back: 20.00 of return credit.
    With `refund`, that much cash came back already (a refund row)."""
    refunded = (
        f"""
        from apps.stock.services.refunds import add_refund
        row, _ = add_refund(s.pk, actor=owner, entry_key=uuid4(), paid_on=timezone.localdate(),
                            method="cash", amount=Decimal("{refund}"), reference="E2E-REF")
        refund_id = row.pk
        """
        if refund
        else "refund_id = None"
    )
    return _orm(f"""
        from apps.stock.models import StockLot
        from apps.stock.services.returns import ReturnLineInput, receive_return
        s = suppliers.create_supplier(actor=owner, name="{stamp} Fornitore")
        p, _ = purchases.receive_purchase(
            actor=owner, entry_key=uuid4(), supplier_id=s.pk, date=timezone.localdate(),
            invoice_ref="E2E-" + uuid4().hex[:6],
            lines=[purchases.LineInput({rosa_variant}, 5, Decimal("4.00"))])
        lot = StockLot.objects.get(purchase_line__purchase=p)
        ret, _ = receive_return(
            actor=owner, entry_key=uuid4(), supplier_id=s.pk, date=timezone.localdate(),
            credit_ref="NC-E2E", lines=[ReturnLineInput(lot.pk, 5, lot.unit_cost)])
        {refunded}
        print(json.dumps({{"supplier": s.pk, "purchase": p.pk, "number": p.number,
                           "ret": ret.pk, "ret_number": ret.number, "refund": refund_id}}))
    """)


@pytest.fixture
def refund_data() -> Iterator[dict[str, Any]]:
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data.update(seed_credited_supplier(stamp, data["rosa_variant"]))
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


@pytest.fixture(scope="module")
def layout_data() -> Iterator[dict[str, Any]]:
    """One set for the layout matrix: 20.00 of return credit and a 5.00 refund (net 15.00)."""
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data.update(seed_credited_supplier(stamp, data["rosa_variant"], refund="5.00"))
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


# ---- helpers ------------------------------------------------------------------------------------


def _toasts(page: Page) -> str:
    return " | ".join(page.locator(".p-toast-text").all_inner_texts())


def _problems(page: Page, width: int, errors: list[str]) -> list[str]:
    return page.evaluate(CHECK_JS, limits(width, portal=True)) + _only_real_errors(errors)


def _pills(page: Page) -> str:
    return " ".join(page.locator(".s-supbar-pills").inner_text().split())


def _go_supplier(page: Page, base: str, supplier_id: int) -> None:
    page.goto(f"{base}/portal/suppliers/{supplier_id}/", wait_until="networkidle")
    page.evaluate("() => { window.__spa = 1; }")


def _login_ok(page: Page) -> None:
    assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"


def _in_place(page: Page, selector: str, what: str) -> None:
    """Tap a link like a user does: the page changes without a reload (D0011)."""
    with page_change(page):
        _tap(page, selector)
    assert page.evaluate("() => window.__spa === 1"), f"{what} reloaded the page"


# ---- layout of every page at every width -------------------------------------------------------

LAYOUT_PAGES = ["SUPPLIER", "REFUND", "REFUND_VOID", "LEDGER", "PURCHASE"]


def _resolve(key: str, d: dict[str, Any]) -> str:
    sid = d["supplier"]
    return {
        "SUPPLIER": f"/portal/suppliers/{sid}/",
        "REFUND": f"/portal/suppliers/{sid}/refund/",
        "REFUND_VOID": f"/portal/suppliers/{sid}/refunds/{d['refund']}/void/",
        "LEDGER": f"/portal/suppliers/{sid}/ledger/",
        "PURCHASE": f"/portal/purchases/{d['purchase']}/",
    }[key]


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("key", LAYOUT_PAGES)
def test_refund_pages_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, layout_data, key: str, width: int
) -> None:
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    target = _resolve(key, layout_data)
    response = page.goto(f"{e2e_base_url}{target}", wait_until="networkidle")
    assert response is not None and response.status == 200, f"{target}: {response}"
    page.screenshot(path=str(screenshot_dir / f"srefund-{key.lower()}-{width}.png"))
    problems = _problems(page, width, errors)
    assert not problems, f"{target} @ {width}px:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("width", WIDTHS)
def test_supplier_page_shows_net_credit_refund_and_return_credit(
    owner, e2e_base_url: str, layout_data, width: int
) -> None:
    d = layout_data
    page = owner(width)
    errors = _watch_console(page)
    _go_supplier(page, e2e_base_url, d["supplier"])
    assert "Credit €15.00" in _pills(page), _pills(page)  # 20.00 return credit - 5.00 refund
    history = page.locator("#payments .s-sph-item")
    expect(history).to_have_count(2)
    text = history.all_inner_texts()
    joined = " ".join(text)
    assert "Refund received" in joined and "E2E-REF" in joined, joined
    assert d["ret_number"] in joined and "Return credit" in joined, joined
    # the return credit's Void goes to the return, never to a payment void page
    hrefs = page.locator("#payments a.s-payvoid").evaluate_all("els => els.map(e => e.href)")
    assert any(f"/purchase-returns/{d['ret']}/void/" in h for h in hrefs), hrefs
    assert not any("/payments/" in h for h in hrefs), hrefs
    assert any(f"/refunds/{d['refund']}/void/" in h for h in hrefs), hrefs
    assert not _only_real_errors(errors), errors


# ---- the refund flow, in place -----------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_record_refund_then_void_it(
    owner, e2e_base_url: str, screenshot_dir: Path, refund_data, width: int
) -> None:
    d = refund_data
    sid = d["supplier"]
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    _go_supplier(page, e2e_base_url, sid)
    assert "Credit €20.00" in _pills(page), _pills(page)
    _in_place(page, "a.s-supbar-btn[href$='/refund/']", "Record refund")
    assert page.url.endswith(f"/portal/suppliers/{sid}/refund/"), page.url
    html = page.content()
    assert 'value="return_credit"' not in html

    # more than the credit: refused, nothing saved, the typed values stay
    page.fill("#id_amount", "20.01")
    _in_place(page, "#refund-form button[type='submit']", "a refused refund")
    assert "more than the supplier" in page.locator(".p-alert, .err").first.inner_text()
    assert page.locator("#id_amount").input_value() == "20.01"
    page.screenshot(path=str(screenshot_dir / f"srefund-error-{width}.png"))

    # a good one
    page.fill("#id_amount", "8")
    _tap_el(page, page.locator("label.s-seg-opt:has(input[value='bank_transfer'])").first)
    page.fill("#id_reference", "TRN-REF-1")
    _in_place(page, "#refund-form button[type='submit']", "saving the refund")
    assert "Refund saved" in _toasts(page), _toasts(page)
    assert re.search(rf"/portal/suppliers/{sid}/(#payments)?$", page.url), page.url
    assert "Credit €12.00" in _pills(page), _pills(page)
    refund_item = page.locator("#payments .s-sph-item", has_text="Refund received")
    expect(refund_item).to_have_count(1)
    assert "€8.00" in refund_item.inner_text() and "TRN-REF-1" in refund_item.inner_text()
    page.screenshot(path=str(screenshot_dir / f"srefund-history-{width}.png"))

    # the ledger shows the return (-) and the refund (+), never a Payment row; since the
    # 2026-12-27 design pass the Ledger button opens the report modal over the supplier page
    here = page.url
    _tap(page, "a.s-supbar-btn[data-report-modal][href$='/ledger/']")
    expect(page.locator("#report-modal[open]")).to_have_count(1)
    expect(page.locator("#report-modal [data-report-modal-box][data-state=ready]")).to_have_count(
        1, timeout=20000
    )
    assert page.url == here, "the ledger link left the supplier page"
    doc = page.frame_locator("#rm-frame").locator(".r-doc")
    expect(doc).to_contain_text("Purchase return")
    body = doc.inner_text()
    assert "Purchase return" in body and "Refund received" in body, body
    assert d["ret_number"] in body and "NC-E2E" in body, body
    assert "Payment" not in body.replace("Payments to", ""), body
    # the column heads show on the paper layout (a frame of 640 px or more); narrower frames get
    # cards whose labels are CSS content. The heads are upper case on screen.
    if page.evaluate("() => document.getElementById('rm-frame').clientWidth >= 640"):
        heads = body.lower()
        assert "owed (+)" in heads and "paid / returned (\u2212)" in heads, body
    page.keyboard.press("Escape")  # close the modal: the supplier page is still there
    expect(page.locator("#report-modal[open]")).to_have_count(0)
    assert page.evaluate("() => window.__spa === 1"), "closing the ledger reloaded the page"

    # void the refund: the credit is back to 20.00
    _in_place(page, "#payments .s-sph-item:has-text('Refund received') a.s-payvoid", "refund void")
    assert page.url.endswith("/void/") and "/refunds/" in page.url, page.url
    page.screenshot(path=str(screenshot_dir / f"srefund-void-{width}.png"))
    page.locator("form [name='reason']").first.fill("Typed the wrong amount")
    _in_place(page, "button.btn-danger", "voiding the refund")
    assert "Refund voided" in _toasts(page), _toasts(page)
    assert "Credit €20.00" in _pills(page), _pills(page)
    voided = page.locator("#payments .s-sph-item.is-voided")
    expect(voided).to_have_count(1)
    assert "Typed the wrong amount" in voided.inner_text()
    assert voided.locator("a.s-payvoid").count() == 0
    assert not _only_real_errors(errors), errors


@pytest.mark.parametrize("width", WIDTHS)
def test_return_credit_void_goes_to_the_return(
    owner, e2e_base_url: str, refund_data, width: int
) -> None:
    d = refund_data
    page = owner(width)
    errors = _watch_console(page)
    _go_supplier(page, e2e_base_url, d["supplier"])
    _in_place(page, "#payments a.s-payvoid", "the return credit's Void")
    assert page.url.endswith(f"/portal/purchase-returns/{d['ret']}/void/"), page.url
    assert not _only_real_errors(errors), errors


@pytest.mark.parametrize("width", WIDTHS)
def test_purchase_page_shows_returned_and_the_ret_link(
    owner, e2e_base_url: str, refund_data, width: int
) -> None:
    d = refund_data
    page = owner(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/purchases/{d['purchase']}/", wait_until="networkidle")
    page.evaluate("() => { window.__spa = 1; }")
    assert "Returned: 5 pcs" in page.locator(".s-dlines").inner_text()
    link = page.locator(f"a[href$='/portal/purchase-returns/{d['ret']}/']").first
    expect(link).to_be_visible()
    assert d["ret_number"] in link.inner_text()
    _in_place(page, f"a[href$='/portal/purchase-returns/{d['ret']}/']", "the RET link")
    assert page.url.endswith(f"/portal/purchase-returns/{d['ret']}/"), page.url
    assert not _only_real_errors(errors), errors


def test_pay_supplier_does_not_offer_return_credit(owner, e2e_base_url: str, refund_data) -> None:
    page = owner(390)
    page.goto(f"{e2e_base_url}/portal/suppliers/{refund_data['supplier']}/pay/")
    html = page.content()
    assert 'value="return_credit"' not in html and "Return credit" not in html
    assert 'value="cash"' in html
