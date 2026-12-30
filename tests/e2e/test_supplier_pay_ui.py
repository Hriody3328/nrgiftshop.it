# ruff: noqa: F811  (the `owner` fixture is imported from test_stock_ui)
"""Pay supplier (plan-020) in a real browser at 360 / 390 / 768 / 1280 px.

The page `/portal/suppliers/<id>/pay/`: typing the amount spreads it oldest first, ticks and row
amounts follow the rules of static/portal/supplier-pay.js, Save books one supplier payment that
shows on every purchase it paid and in the supplier's history; a payment above the dues becomes
credit that the next purchase of the supplier uses; a void reopens the purchases. Every page is also
checked for horizontal scroll, tap targets and console errors, and entered by a boosted click
(no reload, `window.__spa`, D0011).

Every test seeds its own `ZZE2E<ms>` products and supplier with three due purchases (through the
services, on the e2e database) and retires them afterwards. Needs the e2e server (see conftest.py):

    E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python -m pytest \\
      tests/e2e/test_supplier_pay_ui.py -m mobile -q -p no:randomly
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

DUES = ("40.00", "25.00", "30.00")  # oldest first; the supplier owes 95.00 in all


def seed_supplier_with_dues(stamp: str, rosa_variant: int, *, pay: str | None = None) -> dict:
    """A supplier with three unpaid purchases (dated 4, 3 and 2 days ago, DUES). With `pay`, one
    supplier payment of that amount is booked over the first two (40.00 and 10.00): any rest is
    credit."""
    placed = (
        f"""
        from apps.stock.services.supplier_payments import Allocation, pay_supplier
        pay, _ = pay_supplier(
            s.pk, actor=owner, entry_key=uuid4(), paid_on=timezone.localdate(), method="cash",
            amount=Decimal("{pay}"),
            allocations=[Allocation(ids[0], Decimal("40.00"), Decimal("40.00")),
                         Allocation(ids[1], Decimal("10.00"), Decimal("25.00"))])
        payment = pay.pk
        """
        if pay
        else "payment = None"
    )
    return _orm(f"""
        from datetime import timedelta
        from apps.stock.models import Purchase
        s = suppliers.create_supplier(actor=owner, name="{stamp} Fornitore")
        ids = []
        for days, cost in zip((4, 3, 2), {list(DUES)!r}):
            p, _ = purchases.receive_purchase(
                actor=owner, entry_key=uuid4(), supplier_id=s.pk,
                date=timezone.localdate() - timedelta(days=days),
                invoice_ref="E2E-" + uuid4().hex[:6],
                lines=[purchases.LineInput({rosa_variant}, 1, Decimal(cost))])
            ids.append(p.pk)
        {placed}
        numbers = [Purchase.objects.get(pk=i).number for i in ids]
        print(json.dumps({{"supplier": s.pk, "purchases": ids, "numbers": numbers,
                           "payment": payment}}))
    """)


@pytest.fixture
def pay_data() -> Iterator[dict[str, Any]]:
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data.update(seed_supplier_with_dues(stamp, data["rosa_variant"]))
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


@pytest.fixture(scope="module")
def layout_data() -> Iterator[dict[str, Any]]:
    """One set for the layout matrix: a supplier with a payment (credit 10.00) and 3 purchases."""
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data.update(seed_supplier_with_dues(stamp, data["rosa_variant"], pay="60.00"))
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


# ---- helpers ------------------------------------------------------------------------------------


def _rows(page: Page) -> Any:
    return page.locator("[data-spay-row]")


def _state(page: Page) -> list[list[Any]]:
    """[ticked, typed amount] of every row, in page order."""
    return page.evaluate("""() => [...document.querySelectorAll('[data-spay-row]')].map(
        r => [r.querySelector('[data-spay-tick]').checked,
              r.querySelector('[data-spay-part]').value])""")


def _amount(page: Page) -> str:
    return page.locator("[data-spay-amount]").input_value()


def _line(page: Page) -> str:
    return " ".join(page.locator("[data-spay-line]").inner_text().split())


def _tick(page: Page, index: int) -> None:
    """Tap the tick of a row like a user does (its label), scrolled to the centre first."""
    label = _rows(page).nth(index).locator("label.s-spay-tick")
    label.evaluate("e => e.scrollIntoView({block: 'center'})")
    _tap_el(page, label)


def _type_row(page: Page, index: int, value: str) -> None:
    box = _rows(page).nth(index).locator("[data-spay-part]")
    box.evaluate("e => e.scrollIntoView({block: 'center'})")
    box.fill(value)
    box.press("Tab")  # a finished box is tidied ("5" -> "5.00")


def _type_amount(page: Page, value: str) -> None:
    box = page.locator("[data-spay-amount]")
    box.evaluate("e => e.scrollIntoView({block: 'center'})")
    box.fill(value)


def _go_supplier(page: Page, base: str, supplier_id: int) -> None:
    page.goto(f"{base}/portal/suppliers/{supplier_id}/", wait_until="networkidle")


def _open_pay(page: Page, base: str, supplier_id: int, rows: int = 3) -> None:
    """The supplier page's Pay supplier button, tapped: the page changes in place (D0011)."""
    _go_supplier(page, base, supplier_id)
    page.evaluate("() => { window.__spa = 1; }")
    with page_change(page):
        _tap(page, "a.s-supbar-btn[href$='/pay/']")
    assert page.evaluate("() => window.__spa === 1"), "Pay supplier reloaded the page"
    assert page.url.endswith(f"/portal/suppliers/{supplier_id}/pay/"), page.url
    expect(_rows(page)).to_have_count(rows)


def _method(page: Page, value: str = "cash") -> None:
    _tap_el(page, page.locator(f"label.s-seg-opt:has(input[value='{value}'])").first)
    expect(page.locator(f"input[name='pay_method'][value='{value}']")).to_be_checked()


def _save(page: Page) -> None:
    page.evaluate("() => { window.__spa = 1; }")
    with page_change(page):
        _tap(page, "[data-spay-save]")
    assert page.evaluate("() => window.__spa === 1"), "saving reloaded the page"


def _toasts(page: Page) -> str:
    return " | ".join(page.locator(".p-toast-text").all_inner_texts())


def _problems(page: Page, width: int, errors: list[str]) -> list[str]:
    return page.evaluate(CHECK_JS, limits(width, portal=True)) + _only_real_errors(errors)


def _paybox(page: Page, base: str, purchase_id: int) -> str:
    page.goto(f"{base}/portal/purchases/{purchase_id}/", wait_until="networkidle")
    return " ".join(page.locator("section.s-paybox .s-paysum-key").inner_text().split())


def _login_ok(page: Page) -> None:
    assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"


# ---- layout of every plan-020 page at every width ---------------------------------------------

LAYOUT_PAGES = ["SUPPLIER", "PAY", "PAY_ONE", "PAYMENT_VOID", "PURCHASE_PART"]


def _resolve(key: str, d: dict[str, Any]) -> str:
    sid, first, last = d["supplier"], d["purchases"][0], d["purchases"][2]
    return {
        "SUPPLIER": f"/portal/suppliers/{sid}/",
        "PAY": f"/portal/suppliers/{sid}/pay/",
        "PAY_ONE": f"/portal/suppliers/{sid}/pay/?purchase={last}",
        "PAYMENT_VOID": f"/portal/suppliers/{sid}/payments/{d['payment']}/void/",
        "PURCHASE_PART": f"/portal/purchases/{first}/",
    }[key]


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("key", LAYOUT_PAGES)
def test_pay_pages_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, layout_data, key: str, width: int
) -> None:
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    target = _resolve(key, layout_data)
    response = page.goto(f"{e2e_base_url}{target}", wait_until="networkidle")
    assert response is not None and response.status == 200, f"{target}: {response}"
    page.screenshot(path=str(screenshot_dir / f"spay-{key.lower()}-{width}.png"))
    problems = _problems(page, width, errors)
    assert not problems, f"{target} @ {width}px:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("width", WIDTHS)
def test_pay_page_in_place_navigation_and_back(
    owner, e2e_base_url: str, layout_data, width: int
) -> None:
    """Supplier page -> Pay supplier -> back arrow, and Pay supplier -> a purchase link.

    No reload on either way."""
    sid = layout_data["supplier"]
    page = owner(width)
    errors = _watch_console(page)
    _open_pay(page, e2e_base_url, sid, rows=2)
    with page_change(page):
        _tap(page, "a.p-back")
    assert page.evaluate("() => window.__spa === 1"), "the back arrow reloaded the page"
    assert page.url.endswith(f"/portal/suppliers/{sid}/"), page.url
    expect(page.locator("a.s-supbar-btn[href$='/pay/']")).to_be_visible()
    # the history's Void link and a purchase page are reached in place too
    with page_change(page):
        _tap(page, "#payments a.s-payvoid")
    assert page.evaluate("() => window.__spa === 1"), "the void link reloaded the page"
    assert page.url.endswith("/void/"), page.url
    assert not _only_real_errors(errors), errors


# ---- the back arrow goes back to the page it came from (owner 2026-12-22) ---------------------


def _go(page: Page, selector: str) -> None:
    with page_change(page):
        _tap(page, selector)


def _here(page: Page) -> str:
    return page.evaluate("() => location.pathname + location.search")


def _arrow(page: Page) -> str:
    return page.locator("a.p-back").first.get_attribute("href") or ""


@pytest.mark.parametrize("width", [390, 1280])
def test_back_arrow_goes_to_the_page_it_came_from(
    owner, e2e_base_url: str, pay_data, width: int
) -> None:
    """Supplier list -> supplier -> a purchase, the ledger, a new return, Pay: each arrow goes back
    to the supplier, the supplier's to the filtered list. A sent form is never a place to go back
    to; the browser's back button keeps the trail; the supplier page shows its data and edits in
    place; a page opened in a new tab uses the server's link. No page change reloads."""
    sid, stamp = pay_data["supplier"], pay_data["stamp"]
    sup = f"/portal/suppliers/{sid}/"
    listed = f"/portal/suppliers/?q={stamp}"
    page = owner(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}{listed}", wait_until="networkidle")
    page.evaluate("() => { window.__spa = 1; }")
    _go(page, f"li.s-suprow a.s-link[href='{sup}']")
    assert _here(page) == sup and _arrow(page) == listed

    # each related page goes back to the supplier (the Ledger opens the report modal over the
    # supplier page since the 2026-12-27 design pass, so it has no back arrow: checked below)
    for opener in (
        "a.s-surlink",  # a recent purchase
        "a.s-supbar-btn[href*='/purchase-returns/new/']",
        "a.s-suppay",
    ):
        _go(page, opener)
        assert _arrow(page) == sup, (opener, _here(page))
        _go(page, "a.p-back")
        assert _here(page) == sup, opener
    # the Ledger opens in the report modal; closing it leaves the supplier page as it was
    _tap(page, "a.s-supbar-btn[data-report-modal][href$='/ledger/']")
    expect(page.locator("#report-modal[open]")).to_have_count(1)
    assert _here(page) == sup, "the ledger link left the supplier page"
    page.keyboard.press("Escape")
    expect(page.locator("#report-modal[open]")).to_have_count(0)
    assert _here(page) == sup and _arrow(page) == listed
    _go(page, "a.s-suppay")
    assert page.locator("a.s-spay-cancel").get_attribute("href") == sup
    _go(page, "a.s-spay-cancel")
    assert _here(page) == sup and _arrow(page) == listed

    # a new purchase saved from the supplier: its page goes back to the supplier, not to the form
    _go(page, "a.s-supbar-btn[href*='/purchases/new/']")
    _pick(page, f"{stamp} Ros", f"{stamp} Rosa")
    page.locator("#pl-lines [data-line]").first.locator("[data-rate]").fill("5")
    _go(page, "button.s-save")
    # Seen once a night on CI (1280 px, fresh DB): the save stayed on the form. Say what it showed.
    shown = page.locator(".err, .s-err, .p-toast, [role=alert]").all_inner_texts()
    assert re.fullmatch(r"/portal/purchases/\d+/", _here(page)), (_here(page), shown)
    assert _arrow(page) == sup
    _go(page, "a.p-back")
    assert _here(page) == sup

    # Pay all, saved: back on the supplier page, whose arrow still goes to the list
    _go(page, "a.s-suppay")
    _tap(page, "[data-spay-all]")
    _method(page)
    _save(page)
    assert _here(page) == sup and _arrow(page) == listed
    # the browser's back button: the pay form again, and its arrow to the supplier
    with page_change(page):
        page.go_back()
    assert _here(page) == f"{sup}pay/" and _arrow(page) == sup
    _go(page, "a.p-back")
    assert _here(page) == sup and _arrow(page) == listed

    # the supplier's data is shown; Edit opens the form in place; Save stays on the page
    expect(page.locator(".s-supinfo")).to_be_visible()
    expect(page.locator("#supplier-form [name='phone']")).to_be_hidden()
    _tap(page, "[data-sup-edit]")
    expect(page.locator("#supplier-form [name='phone']")).to_be_visible()
    expect(page.locator(".s-supinfo")).to_be_hidden()
    assert not _problems(page, width, errors)
    page.fill("#supplier-form [name='phone']", "+39 06 5550001")
    _go(page, "#supplier-form button.s-supnew-save")
    assert _here(page) == sup and "Saved." in _toasts(page)
    expect(page.locator(".s-supinfo a[href^='tel:']")).to_have_text("+39065550001")
    expect(page.locator("#supplier-form [name='phone']")).to_be_hidden()
    # Cancel puts the saved value back
    _tap(page, "[data-sup-edit]")
    page.fill("#supplier-form [name='phone']", "+39 06 1")
    _tap(page, "[data-sup-cancel]")
    expect(page.locator(".s-supinfo")).to_be_visible()
    assert page.locator("#supplier-form [name='phone']").input_value() == "+39065550001"

    _go(page, "a.p-back")
    assert _here(page) == listed
    assert page.evaluate("() => window.__spa === 1"), "a page change reloaded the page"
    assert not _only_real_errors(errors), errors

    # a purchase opened in a new tab: its arrow is the server's link, the purchase list
    tab = page.context.new_page()
    tab.goto(f"{e2e_base_url}/portal/purchases/{pay_data['purchases'][0]}/")
    assert tab.locator("a.p-back").first.get_attribute("href") == "/portal/purchases/"


# ---- amount, ticks and rows -------------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_amount_spreads_oldest_first_and_rows_can_be_edited(
    owner, e2e_base_url: str, screenshot_dir: Path, pay_data, width: int
) -> None:
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    _open_pay(page, e2e_base_url, pay_data["supplier"])

    # opened from the supplier page: amount empty, nothing ticked, Save refused
    assert _amount(page) == ""
    assert _state(page) == [[False, ""], [False, ""], [False, ""]]
    expect(page.locator("[data-spay-save]")).to_be_disabled()
    expect(page.locator("[data-spay-spread]")).to_be_hidden()

    # the amount spreads oldest first: 40.00 (the first due), 10.00 of the second, none on the third
    _type_amount(page, "50")
    assert _state(page) == [[True, "40.00"], [True, "10.00"], [False, ""]]
    assert re.search(r"Placed €50\.00 of €50\.00", _line(page)), _line(page)
    expect(page.locator("[data-spay-save]")).to_be_enabled()
    expect(page.locator("[data-spay-spread]")).to_be_hidden()
    page.screenshot(path=str(screenshot_dir / f"spay-spread-{width}.png"))

    # a row typed by hand: the rest goes to credit and "Spread again" shows; the amount is kept
    _type_row(page, 1, "5")
    assert _state(page)[1] == [True, "5.00"]
    assert _amount(page) == "50.00"
    line = _line(page)
    assert "Placed €45.00 of €50.00" in line and "€5.00 goes to credit" in line, line
    expect(page.locator("[data-spay-spread]")).to_be_visible()
    # typing the amount again does not undo the hand-typed row
    _type_amount(page, "50")
    assert _state(page)[1] == [True, "5.00"]
    _tap(page, "[data-spay-spread]")
    assert _state(page) == [[True, "40.00"], [True, "10.00"], [False, ""]]
    expect(page.locator("[data-spay-spread]")).to_be_hidden()

    # unticking clears the row; ticking another with an amount typed takes what is left of it
    _tick(page, 1)
    assert _state(page) == [[True, "40.00"], [False, ""], [False, ""]]
    assert "€10.00 goes to credit" in _line(page), _line(page)
    _tick(page, 2)
    assert _state(page) == [[True, "40.00"], [False, ""], [True, "10.00"]]
    assert "€0.00 left" in _line(page), _line(page)

    # nothing left: the next tick is placed at 0.00, the line turns red, Save is refused
    _tick(page, 1)
    assert _state(page)[1] == [True, "0.00"]
    expect(page.locator("[data-spay-line]")).to_have_class(re.compile(r"\bis-bad\b"))
    expect(page.locator("[data-spay-save]")).to_be_disabled()
    page.screenshot(path=str(screenshot_dir / f"spay-red-{width}.png"))
    assert not _only_real_errors(errors), errors
    _tick(page, 1)  # untick again: valid once more
    expect(page.locator("[data-spay-save]")).to_be_enabled()

    # a row amount above its due is refused
    _type_row(page, 1, "30")
    expect(page.locator("[data-spay-save]")).to_be_disabled()
    assert not _only_real_errors(errors), errors


@pytest.mark.parametrize("width", WIDTHS)
def test_without_an_amount_ticks_fill_the_due_and_the_amount_follows(
    owner, e2e_base_url: str, pay_data, width: int
) -> None:
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    _open_pay(page, e2e_base_url, pay_data["supplier"])
    _tick(page, 0)
    assert _state(page)[0] == [True, "40.00"]
    assert _amount(page) == "40.00"
    _tick(page, 2)
    assert _state(page) == [[True, "40.00"], [False, ""], [True, "30.00"]]
    assert _amount(page) == "70.00"
    assert re.search(r"Placed €70\.00 of €70\.00", _line(page)), _line(page)
    _tick(page, 0)  # untick: the row clears and the amount follows the sum
    assert _state(page)[0] == [False, ""]
    assert _amount(page) == "30.00"
    _tick(page, 0)
    _tick(page, 1)
    assert _amount(page) == "95.00"
    # a row amount typed by hand moves the amount too
    _type_row(page, 2, "20")
    assert _amount(page) == "85.00"
    assert not _only_real_errors(errors), errors


def test_pre_ticked_from_a_purchase_link(owner, e2e_base_url: str, pay_data) -> None:
    """`?purchase=<id>` opens with just that purchase ticked at its due, the amount equal to it."""
    page = owner(390)
    _login_ok(page)
    sid, third = pay_data["supplier"], pay_data["purchases"][2]
    page.goto(
        f"{e2e_base_url}/portal/suppliers/{sid}/pay/?purchase={third}", wait_until="networkidle"
    )
    assert _state(page) == [[False, ""], [False, ""], [True, "30.00"]]
    assert _amount(page) == "30.00"
    # the pre-tick is a hand choice: a smaller amount typed later keeps the money on that purchase
    _type_amount(page, "10")
    assert _state(page) == [[False, ""], [False, ""], [True, "30.00"]]


# ---- saving, history, void -----------------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_save_shows_on_purchases_and_history_then_void_reopens_them(
    owner, e2e_base_url: str, screenshot_dir: Path, pay_data, width: int
) -> None:
    sid, ids = pay_data["supplier"], pay_data["purchases"]
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    _open_pay(page, e2e_base_url, sid)
    _type_amount(page, "50")
    _method(page, "bank_transfer")
    page.fill("#id_reference", "TRN-E2E")
    _save(page)
    assert page.url.endswith(f"/portal/suppliers/{sid}/"), page.url
    assert "Payment saved" in _toasts(page), _toasts(page)

    # the supplier page: Due 45.00 (95 - 50), no credit, the payment in the history with its parts
    pills = " ".join(page.locator(".s-supbar-pills").inner_text().split())
    assert "Due €45.00" in pills and "Credit" not in pills, pills
    item = page.locator("#payments .s-sph-item")
    expect(item).to_have_count(1)
    assert "€50.00" in item.inner_text() and "TRN-E2E" in item.inner_text()
    assert "2 purchases" in item.inner_text(), item.inner_text()
    item.locator("details.s-sph-parts > summary").click()
    parts = item.locator("details.s-sph-parts li")
    expect(parts).to_have_count(2)
    assert "€40.00" in parts.nth(0).inner_text() and "€10.00" in parts.nth(1).inner_text()
    page.screenshot(path=str(screenshot_dir / f"spay-history-{width}.png"))
    assert not _only_real_errors(errors), errors

    # each purchase shows its part; a part has no Void link of its own
    page.goto(f"{e2e_base_url}/portal/purchases/{ids[0]}/", wait_until="networkidle")
    part = page.locator(".s-payitem").first
    assert "€40.00" in part.inner_text()
    assert "Part of supplier payment of" in part.inner_text(), part.inner_text()
    assert part.locator("a.s-payvoid").count() == 0
    assert page.locator("a.s-payvoid").count() == 0
    assert "Due €0.00" in _paybox(page, e2e_base_url, ids[0]) or "€0.00" in _paybox(
        page, e2e_base_url, ids[0]
    )
    assert "15.00" in _paybox(page, e2e_base_url, ids[1])
    assert "30.00" in _paybox(page, e2e_base_url, ids[2])
    assert not _only_real_errors(errors), errors

    # void the whole supplier payment: the void page lists the purchases that owe again
    _go_supplier(page, e2e_base_url, sid)
    with page_change(page):
        _tap(page, "#payments a.s-payvoid")
    consq = page.locator("ul.s-consq li")
    expect(consq).to_have_count(2)
    assert pay_data["numbers"][0] in consq.nth(0).inner_text()
    assert "€40.00" in consq.nth(0).inner_text() and "€10.00" in consq.nth(1).inner_text()
    page.screenshot(path=str(screenshot_dir / f"spay-void-{width}.png"))
    assert not _only_real_errors(errors), errors
    page.locator("form [name='reason']").first.fill("Paid the wrong supplier")
    with page_change(page):
        _tap(page, "button.btn-danger")
    assert "voided" in _toasts(page).lower(), _toasts(page)
    assert re.search(rf"/portal/suppliers/{sid}/(#payments)?$", page.url), page.url
    item = page.locator("#payments .s-sph-item")
    expect(item).to_have_class(re.compile(r"\bis-voided\b"))
    assert "Paid the wrong supplier" in item.inner_text()
    assert item.locator("a.s-payvoid").count() == 0
    pills = " ".join(page.locator(".s-supbar-pills").inner_text().split())
    assert "Due €95.00" in pills, pills

    # every purchase owes its full due again; the part is struck through
    assert "40.00" in _paybox(page, e2e_base_url, ids[0])
    assert "Due" in _paybox(page, e2e_base_url, ids[0]) and "is-voided" in (
        page.locator(".s-payitem").first.get_attribute("class") or ""
    )
    assert "25.00" in _paybox(page, e2e_base_url, ids[1])
    assert "30.00" in _paybox(page, e2e_base_url, ids[2])
    assert not _only_real_errors(errors), errors


@pytest.mark.parametrize("width", WIDTHS)
def test_amount_above_the_dues_goes_to_credit_and_the_next_purchase_uses_it(
    owner, e2e_base_url: str, screenshot_dir: Path, pay_data, width: int
) -> None:
    sid, stamp = pay_data["supplier"], pay_data["stamp"]
    page = owner(width)
    _login_ok(page)
    errors = _watch_console(page)
    _open_pay(page, e2e_base_url, sid)
    _type_amount(page, "120")
    assert _state(page) == [[True, "40.00"], [True, "25.00"], [True, "30.00"]]
    line = _line(page)
    assert "Placed €95.00 of €120.00" in line and "€25.00 goes to credit" in line, line
    _method(page)
    _save(page)
    assert "€25.00 is kept as credit" in _toasts(page), _toasts(page)
    pills = page.locator(".s-supbar-pills")
    assert "Due €0.00" in " ".join(pills.inner_text().split())
    expect(pills.locator(".p-pill.warn")).to_contain_text("Credit €25.00")
    assert "credit now €25.00" in page.locator("#payments .s-sph-item").inner_text()
    assert not _only_real_errors(errors), errors

    # a new purchase for this supplier: the form says the credit will be used, the save uses it
    page.goto(f"{e2e_base_url}/portal/purchases/new/", wait_until="networkidle")
    _pick(page, f"{stamp} Ros", f"{stamp} Rosa")
    line_el = page.locator("#pl-lines [data-line]").first
    line_el.locator("[data-qty]").fill("1")
    line_el.locator("[data-rate]").fill("40")
    pick_supplier(page, f"{stamp} Fornitore")
    note = page.locator("#supplier-credit .s-credit-note")
    expect(note).to_contain_text("Supplier credit €25.00 will be used")
    page.screenshot(path=str(screenshot_dir / f"spay-credit-hint-{width}.png"))
    assert not _only_real_errors(errors), errors
    _tap(page, "button.s-save")
    page.wait_for_url(re.compile(r"/portal/purchases/\d+/$"))
    page.wait_for_load_state("networkidle")
    assert "Credit €25.00 used, €15.00 still due" in _toasts(page), _toasts(page)
    assert "15.00" in " ".join(page.locator("section.s-paybox .s-paysum-key").inner_text().split())

    # the credit is spent
    _go_supplier(page, e2e_base_url, sid)
    pills = " ".join(page.locator(".s-supbar-pills").inner_text().split())
    assert "Due €15.00" in pills and "Credit" not in pills, pills
    assert not _only_real_errors(errors), errors
