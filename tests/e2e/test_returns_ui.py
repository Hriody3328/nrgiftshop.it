# ruff: noqa: F811  (the `new_page` fixture is imported from test_stock_ui)
"""Returns (plan-012 slice A) in a real browser at 360 and 1280 px.

One life of a return: Sales -> Returns opens in place; staff start it from the order page (Find,
two units, a reason); the owner approves; staff receive 1 back to stock and 1 damaged (both show in
the stock pages); the owner closes it without a refund. A second return is rejected. Every page is
also loaded directly and checked for horizontal scroll, tap targets and console errors.

The refund: the owner gives a received return back in cash (the refund page asks for the password
and loads normally, not boosted), the order becomes Partially returned; the rest goes the short
way (Everything, Save & check, Save & refund) and the order becomes Returned.

Seeds its own `ZZE2E<ms>` product (a purchase and a counter sale of 3, made by the e2e staff user
of `ops_seed`) through the services on the e2e database. Run e2e files one after another. Needs the
e2e server (see conftest.py):

    E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python -m pytest \\
      tests/e2e/test_returns_ui.py -m mobile -q -p no:randomly
"""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ops_seed import STAFF_EMAIL, STAFF_PASSWORD
from playwright.sync_api import Page, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, _watch_console, limits

# fixtures and seeding helpers of the stock e2e file (same folder)
from test_stock_ui import (  # noqa: F401
    _login,
    _only_real_errors,
    _orm,
    _stamp,
    _tap,
    clear_rate_buckets,
    new_page,
    retire_products,
    seed_products,
)

pytestmark = pytest.mark.mobile

SHOTS = Path(__file__).resolve().parents[2] / ".x" / ".tmp" / "plan012" / "shots"
QTY_BOUGHT, QTY_SOLD = 10, 3


def seed_sale(stamp: str, variant: int) -> dict[str, Any]:
    """A purchase of 10 and a counter sale of 3 by the e2e staff user (status Delivered)."""
    return _orm(f"""
        from apps.accounts import services as accounts
        from apps.orders.pricing import QuoteItem
        from apps.orders.services.counter import CounterPayment, create_counter_sale
        staff = User.objects.filter(email="{STAFF_EMAIL}").first()
        if staff is None:
            staff = accounts.create_staff(
                "{STAFF_EMAIL}", "{STAFF_PASSWORD}", full_name="E2E Ops Staff", language="en")
        else:
            staff.set_password("{STAFF_PASSWORD}")
            staff.is_active = True
            staff.save(update_fields=["password", "is_active"])
        # a new product is inactive until it has a photo: test data, set it directly
        Product.objects.filter(variants__pk={variant}).update(active=True)
        s = suppliers.create_supplier(actor=owner, name="{stamp} Fornitore")
        purchases.receive_purchase(
            actor=owner, entry_key=uuid4(), supplier_id=s.pk, date=timezone.localdate(),
            invoice_ref="E2E-" + uuid4().hex[:6],
            lines=[purchases.LineInput({variant}, {QTY_BOUGHT}, Decimal("4.00"))])
        order = create_counter_sale(
            [QuoteItem({variant}, {QTY_SOLD})], CounterPayment("cash"), actor=staff)
        print(json.dumps({{"order": order.number, "order_id": order.pk}}))
    """)


def stock_of(variant: int) -> dict[str, int]:
    return _orm(f"""
        from apps.stock.models import VariantStock
        s = VariantStock.objects.get(variant_id={variant})
        print(json.dumps({{"on_hand": s.on_hand, "damaged": s.damaged}}))
    """)


@pytest.fixture
def sale() -> Iterator[dict[str, Any]]:
    clear_rate_buckets()
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data.update(seed_sale(stamp, data["rosa_variant"]))
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])


def _mark(page: Page) -> None:
    page.evaluate("() => { window.__spa = 1; }")


def _same_document(page: Page, what: str) -> None:
    assert page.evaluate("() => window.__spa === 1"), f"{what} reloaded the page"


def _check(page: Page, width: int, errors: list[str], name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}-{width}.png"), full_page=width < 1024)
    problems = page.evaluate(CHECK_JS, limits(width, portal=True)) + _only_real_errors(errors)
    assert not problems, f"{name} @ {width}px:\n  " + "\n  ".join(problems)


def _go(page: Page, selector: str) -> None:
    with page_change(page):
        _tap(page, f"{selector} >> visible=true")


def _act(page: Page, name: str) -> None:
    box = page.locator(".r-headacts, .r-actionbar").locator("visible=true")
    if name in ("Reject", "Close without refund"):  # in the header's menu, answered in the dialog
        _tap(page, ".r-menu summary")
        page.locator(".r-menu").get_by_role("link", name=name, exact=True).click()
        expect(page.locator("#pe-modal #r-reason")).to_be_visible()
        page.wait_for_timeout(600)  # the dialog has settled
        return
    button = box.get_by_role("button", name=name, exact=True).or_(
        box.get_by_role("link", name=name, exact=True)
    )
    button.first.evaluate("e => e.scrollIntoView({block: 'center'})")
    with page_change(page):
        button.first.click()


def _status(page: Page) -> str:
    return page.locator(".r-head .p-pill").inner_text().strip()


def _open_returns_from_the_menu(page: Page, width: int) -> None:
    if width < 1024:
        _tap(page, "[data-sheet-open='more-sheet']")
        with page_change(page):
            page.locator("#more-sheet a[href='/portal/returns/']").click()
    else:
        link = page.locator("#p-side-nav a[href='/portal/returns/']")
        if not link.is_visible():
            group = page.locator("#p-side-nav .p-group").filter(
                has=page.locator("a[href='/portal/returns/']")
            )
            group.locator(".p-ghead").click()
        with page_change(page):
            link.click()


@pytest.mark.parametrize("width", [360, 1280])
def test_a_return_from_the_order_page_to_closed(
    new_page, e2e_base_url: str, owner_credentials, sale, width: int
) -> None:
    base = e2e_base_url
    variant = sale["rosa_variant"]
    staff, owner = new_page(width), new_page(width)
    _login(staff, base, STAFF_EMAIL, STAFF_PASSWORD)
    assert "/accounts/login" not in staff.url, "staff login failed"
    _login(owner, base, *owner_credentials)
    staff_errors, owner_errors = _watch_console(staff), _watch_console(owner)

    # Sales -> Returns, in place
    staff.goto(f"{base}/portal/", wait_until="networkidle")
    _mark(staff)
    _open_returns_from_the_menu(staff, width)
    expect(staff.locator("h1")).to_contain_text("Returns")
    _same_document(staff, "the menu")
    _check(staff, width, staff_errors, "list-staff")
    # New return: the sale is among the recent ones; a tap opens it in place
    _go(staff, ".r-newbtn")
    row = f".r-sale[href$='order={sale['order']}']"
    expect(staff.locator(row)).to_be_visible()
    _check(staff, width, staff_errors, "new-pick-staff")
    _go(staff, row)
    expect(staff.locator(".r-form")).to_be_visible()
    expect(staff.locator(".r-find")).to_be_hidden()
    _go(staff, ".r-change")
    # typing searches: the product finds the sale, the whole number opens the form
    with staff.expect_response("**/portal/returns/new/lines/**"):
        staff.fill("#r-order-number", sale["stamp"])
    expect(staff.locator(".r-sale")).to_have_count(1)
    assert "order=" not in staff.url
    with staff.expect_response("**/portal/returns/new/lines/**"):
        staff.fill("#r-order-number", sale["order"])
    expect(staff.locator(".r-form")).to_be_visible()
    assert f"order={sale['order']}" in staff.url
    _same_document(staff, "Find")

    # from the order page: New return
    staff.goto(f"{base}/portal/orders/{sale['order']}/", wait_until="networkidle")
    _mark(staff)
    _go(staff, f"a[href='/portal/returns/new/?order={sale['order']}']")
    _same_document(staff, "New return")
    _check(staff, width, staff_errors, "new-staff")
    plus = staff.locator(".r-pick [data-r-step='1']")
    minus = staff.locator(".r-pick [data-r-step='-1']")
    expect(staff.locator(".r-pick input[data-r-qty]")).to_have_value("1")  # one product: one piece
    _tap(staff, ".r-pick [data-r-step='-1']")
    expect(minus).to_be_disabled()
    _tap(staff, ".r-pick [data-r-tap]")  # the product itself adds the first piece
    _tap(staff, ".r-pick [data-r-step='1']")
    expect(staff.locator("[data-r-picked]")).to_have_text("2 pcs selected")
    expect(staff.locator(".r-pick input[data-r-qty]")).to_have_value("2")
    expect(plus).to_be_enabled()
    staff.locator(".r-radio", has_text="Damaged").click()
    _go(staff, ".r-savebar button")
    _same_document(staff, "Save")
    expect(staff.locator(".r-head .p-pill")).to_have_text("Requested")
    expect(staff.locator(".r-note").first).to_contain_text("Waiting for the owner")
    number = staff.locator(".r-head h1").inner_text().strip()
    path = f"/portal/returns/{number}/"
    _check(staff, width, staff_errors, "detail-requested-staff")

    # the owner approves
    owner.goto(f"{base}{path}", wait_until="networkidle")
    _mark(owner)
    _check(owner, width, owner_errors, "detail-requested-owner")
    _act(owner, "Approve")
    _same_document(owner, "Approve")
    assert _status(owner) == "Approved"
    _check(owner, width, owner_errors, "detail-approved-owner")

    # staff receive 1 back to stock and 1 damaged
    before = stock_of(variant)
    staff.goto(f"{base}{path}", wait_until="networkidle")
    _mark(staff)
    _act(staff, "Receive & check")
    _same_document(staff, "Receive")
    restock = staff.locator("input[name^='restock_']")
    damaged = staff.locator("input[name^='damaged_']")
    expect(restock).to_have_value("0")  # reason "damaged": nothing goes back unless said so
    expect(damaged).to_have_value("2")
    _tap(staff, ".r-count:has(input[name^='restock_']) [data-r-step='1']")
    expect(restock).to_have_value("1")
    expect(damaged).to_have_value("1")  # never more than asked
    expect(staff.locator("[data-r-left]")).to_have_text("0")
    _tap(staff, ".r-count:has(input[name^='damaged_']) [data-r-step='-1']")
    expect(staff.locator("[data-r-left]")).to_have_text("1")
    _tap(staff, ".r-count:has(input[name^='damaged_']) [data-r-step='1']")
    _check(staff, width, staff_errors, "receive-staff")
    _go(staff, ".r-savebar button")
    _same_document(staff, "Save received")
    assert _status(staff) == "Received"
    assert "Value" not in staff.locator("main").inner_text()
    _check(staff, width, staff_errors, "detail-received-staff")
    after = stock_of(variant)
    assert after == {"on_hand": before["on_hand"] + 1, "damaged": before["damaged"] + 1}

    # the existing stock pages show it
    owner.goto(f"{base}/portal/stock/v/{variant}/", wait_until="networkidle")
    expect(owner.locator("main")).to_contain_text("Customer return")
    owner.goto(f"{base}/portal/damaged/?q={sale['stamp']}", wait_until="networkidle")
    expect(owner.locator("main")).to_contain_text(f"{sale['stamp']} Rosa")

    # the owner closes it without a refund
    owner.goto(f"{base}{path}", wait_until="networkidle")
    _mark(owner)
    _check(owner, width, owner_errors, "detail-received-owner")
    _act(owner, "Close without refund")
    _check(owner, width, owner_errors, "close-owner")
    _tap(owner, "#pe-modal .btn-danger")  # without a reason: the dialog stays and says so
    expect(owner.locator("#pe-modal .r-error")).to_have_text("Give a reason.")
    owner_errors.clear()  # the browser logs the 422
    owner.fill("#r-reason", "Exchanged at the counter")
    _go(owner, "#pe-modal .btn-danger")
    _same_document(owner, "Close")
    assert _status(owner) == "Closed"
    _check(owner, width, owner_errors, "detail-closed-owner")

    # the order page: Returns card, timeline
    owner.goto(f"{base}/portal/orders/{sale['order']}/", wait_until="networkidle")
    expect(owner.locator("#returns")).to_contain_text(number)
    expect(owner.locator(".o-head .p-pill:not(.o-chan)").first).to_have_text("Partially returned")
    _check(owner, width, owner_errors, "order-owner")

    # a second return of the last unit, rejected
    _mark(owner)
    _go(owner, f"#returns a[href='/portal/returns/new/?order={sale['order']}']")
    owner.locator(".r-radio", has_text="Other").click()  # the last piece is chosen already
    _go(owner, ".r-savebar button[value='receive']")
    _same_document(owner, "Save & check")
    second_path = owner.url.removeprefix(base).removesuffix("receive/")
    second = second_path.rstrip("/").rsplit("/", 1)[1]
    _tap(owner, "[data-r-fill='damaged']")
    expect(owner.locator("input[name^='damaged_']")).to_have_value("1")
    _tap(owner, "[data-r-fill='restock']")
    expect(owner.locator("input[name^='damaged_']")).to_have_value("0")
    owner.goto(f"{base}{second_path}", wait_until="networkidle")
    assert _status(owner) == "Approved"  # the owner's own return
    assert owner.locator(".r-head h1").inner_text().strip() == second
    for target, name in (
        (f"{second_path}receive/", "receive"),
        (f"{second_path}reject/", "reject"),
    ):
        owner.goto(f"{base}{target}", wait_until="networkidle")
        _check(owner, width, owner_errors, f"{name}-direct-owner")
    _mark(owner)
    owner.fill("#r-reason", "Used item")
    _go(owner, ".r-reason .btn-danger")
    _same_document(owner, "Reject")
    assert _status(owner) == "Rejected"
    _check(owner, width, owner_errors, "detail-rejected-owner")

    # every page on a direct load
    for target, name in (
        ("/portal/returns/", "list"),
        ("/portal/returns/?status=all", "list-all"),
        (f"/portal/returns/?status=all&q={number}", "list-search"),
        ("/portal/returns/new/", "new-empty"),
        (f"/portal/returns/new/?order={sale['order']}", "new-order"),
        (path, "detail-closed"),
    ):
        for page, errors, who in ((owner, owner_errors, "owner"), (staff, staff_errors, "staff")):
            response = page.goto(f"{base}{target}", wait_until="networkidle")
            assert response is not None and response.status == 200, f"{target}: {response}"
            _check(page, width, errors, f"{name}-direct-{who}")

    # the search box updates the list in place
    staff.goto(f"{base}/portal/returns/?status=all", wait_until="networkidle")
    _mark(staff)
    with staff.expect_response("**/portal/returns/?*q=*"):
        staff.fill(".r-list .s-toolbar input[type=search]", number)
    expect(staff.locator(".r-row")).to_have_count(1)
    _same_document(staff, "search")
    _go(staff, ".r-row")
    _same_document(staff, "a row")
    assert number in staff.url
    assert not _only_real_errors(staff_errors), staff_errors


def seed_received(order_id: int, owner_email: str, qty: int) -> str:
    """A return of `qty` units of the counter sale, received and checked (the owner's services)."""
    return _orm(f"""
        from apps.orders.models import OrderLine
        from apps.orders.services.returns import LineAsk, create_return
        from apps.orders.services.returns_receive import receive_return
        boss = User.objects.get(email="{owner_email}")
        line = OrderLine.objects.get(order_id={order_id})
        ret, _ = create_return(
            actor=boss, entry_key=uuid4(), order_id={order_id},
            lines=[LineAsk(line.pk, {qty})], reason="changed_mind")
        receive_return(
            ret.pk, actor=boss, counts={{ret.lines.get().pk: ({qty}, 0)}},
            expected_status=ret.status)
        print(json.dumps(ret.number))
    """)


def _password_if_asked(page: Page, password: str) -> bool:
    if "/accounts/reauthenticate" not in page.url:
        return False
    page.fill("input[name='password']", password)
    page.locator("form:has(input[name='password']) button[type='submit']").first.click()
    page.wait_for_load_state("networkidle")
    return True


def _order_pill(page: Page, base: str, number: str) -> str:
    page.goto(f"{base}/portal/orders/{number}/", wait_until="networkidle")
    return page.locator(".o-head .p-pill:not(.o-chan)").first.inner_text().strip()


@pytest.mark.parametrize("width", [360, 1280])
def test_the_owner_refunds_a_received_return_in_cash(
    new_page, e2e_base_url: str, owner_credentials, sale, width: int
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    first = seed_received(sale["order_id"], email, 1)
    page = new_page(width)
    _login(page, base, email, password)
    errors = _watch_console(page)

    # Refund from the return: a money step, so a normal page load behind the password
    page.goto(f"{base}/portal/returns/{first}/", wait_until="networkidle")
    _mark(page)
    link = (
        page.locator(".r-headacts, .r-actionbar")
        .locator("visible=true")
        .get_by_role("link", name="Refund", exact=True)
    )
    link.first.evaluate("e => e.scrollIntoView({block: 'center'})")
    link.first.click()
    page.wait_for_url("**/accounts/reauthenticate/**")
    assert _password_if_asked(page, password)
    page.wait_for_url(f"**/portal/returns/{first}/refund/")
    assert page.evaluate("() => window.__spa !== 1"), "the refund page was boosted"
    assert page.locator("body").get_attribute("hx-boost") is None
    _check(page, width, errors, "refund-light")
    page.evaluate("() => document.documentElement.setAttribute('data-theme', 'dark')")
    page.wait_for_timeout(600)  # colours fade in: let the screenshot show the end state
    _check(page, width, errors, "refund-dark")
    page.evaluate("() => document.documentElement.setAttribute('data-theme', 'light')")

    # the live sums (returns.js on a normal load)
    total = page.locator("#r-total")
    total_was = total.input_value()
    summed = page.locator("[data-r-sum]")
    expect(total).to_have_value("10.00")
    total.fill("8")
    expect(page.locator("#r-why")).to_have_attribute("required", "")
    expect(page.locator("[data-r-give]")).to_have_text("€8.00")
    expect(page.locator("[data-r-allocated]")).to_have_text("€10.00")
    expect(summed).to_contain_class("r-warn")
    expect(page.locator("#r-why")).to_be_visible()
    total.fill(total_was)
    expect(page.locator("#r-why")).to_be_hidden()  # nothing to explain
    expect(page.locator("#r-why")).not_to_have_attribute("required", "")
    expect(summed).not_to_contain_class("r-warn")

    with page_change(page):
        _tap(page, ".r-refund .r-savebar button")
    page.wait_for_url(f"**/portal/returns/{first}/")
    assert _status(page) == "Refunded"
    expect(page.locator(".p-toast-text").first).to_contain_text("pay the customer by hand")
    expect(page.locator(".r-parts")).to_contain_text("Cash")
    _check(page, width, errors, "refund-detail")
    assert _order_pill(page, base, sale["order"]) == "Partially returned"

    # the rest of the order the short way: Everything, a reason, Save & check, Save & refund
    page.goto(f"{base}/portal/returns/new/?order={sale['order']}", wait_until="networkidle")
    _tap(page, "[data-r-all]")
    page.locator(".r-radio", has_text="Changed mind").click()
    _go(page, ".r-savebar button[value='receive']")
    second = page.url.rstrip("/").rsplit("/", 2)[1]
    _tap(page, ".r-savebar button[value='refund']")
    page.wait_for_url(re.compile(rf"/accounts/reauthenticate/|/{second}/refund/$"))
    page.wait_for_load_state("networkidle")
    if not _password_if_asked(page, password):
        expect(page.locator(".p-toast-text").first).to_have_text("Return received and checked.")
    page.wait_for_url(f"**/portal/returns/{second}/refund/")
    # and on a direct load
    page.goto(f"{base}/portal/returns/{second}/refund/", wait_until="networkidle")
    _password_if_asked(page, password)
    expect(page.locator("#r-total")).to_have_value("20.00")
    _check(page, width, errors, "refund-direct")
    with page_change(page):
        _tap(page, ".r-refund .r-savebar button")
    page.wait_for_url(f"**/portal/returns/{second}/")
    assert _status(page) == "Refunded"
    assert _order_pill(page, base, sale["order"]) == "Returned"
    assert not _only_real_errors(errors), errors
