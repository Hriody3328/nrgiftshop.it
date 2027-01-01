"""plan-008 Build A (portal operations) in a real browser: T47 and the owner / staff split.

T47: a staff member's day on a phone (360 px): Home -> confirm the C order -> deliveries -> out
for delivery -> collect cash and deliver -> ship the standard order (error without a number, then
BRT + number) -> pickup Ready -> wrong / right PIN -> decline and approve a cancel request ->
counter sale -> record payment (and a stale form). The sticky action bar never overlaps the portal
bottom bar. The same staff user sees no profit, no money panel link, and gets 403 on owner URLs.
Owner: profit, owner actions, the password page before "Switch to pay-later", and a cash refund on
a Cancelling order that ends Cancelled.

The orders of the day are seeded by the ORM (`ops_seed.py`), not by clicking through checkout.

    DJANGO_SETTINGS_MODULE=config.settings.e2e \\
      .venv/Scripts/python manage.py runserver 8001 --noreload     # e2e database
    E2E_BASE_URL=http://localhost:8001 E2E_OWNER_PASSWORD=... \\
      .venv/Scripts/python -m pytest tests/e2e/test_orders_ui.py -m mobile -q
"""

import re
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from ops_seed import STAFF_EMAIL, STAFF_PASSWORD, rewind_online_marker, seed_day
from playwright.sync_api import Browser, BrowserContext, Page, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, _login_as_owner, _watch_console, limits

pytestmark = pytest.mark.mobile

HEIGHT = 800
WIDTH = 360
MONEY = r"[\d.]*\d[.,]\d{2}"


@pytest.fixture(scope="module")
def day() -> dict[str, Any]:
    return seed_day()


@pytest.fixture(scope="module")
def english_owner() -> Iterator[None]:
    """The portal is English only for owner and staff, whatever `User.language` holds."""
    yield


@pytest.fixture
def new_context(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int = WIDTH) -> BrowserContext:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        return context

    yield _make
    for context in contexts:
        context.close()


def _staff_page(new_context, base: str, width: int = WIDTH) -> tuple[Page, list[str]]:
    page = new_context(width).new_page()
    errors = _watch_console(page)
    _login_as_owner(page, base, STAFF_EMAIL, STAFF_PASSWORD)  # the portal login form
    assert "/accounts/login" not in page.url, f"staff login failed: {page.url}"
    return page, errors


def _tap(page: Page, loc: Any) -> None:
    loc = loc.first if hasattr(loc, "first") else loc
    if page.evaluate("'ontouchstart' in window"):
        loc.tap()
    else:
        loc.click()


def _go(page: Page, loc: Any) -> None:
    """Tap something that navigates (a link or a form button) and wait for the new page."""
    with page_change(page):
        _tap(page, loc)
    page.wait_for_load_state("networkidle")


def _open(page: Page, base: str, path: str) -> None:
    page.goto(f"{base}{path}", wait_until="networkidle")


def _detail(page: Page, base: str, number: str) -> None:
    _open(page, base, f"/portal/orders/{number}/")


def _flash(page: Page) -> str:
    return " | ".join(page.locator(".p-messages li").all_inner_texts())


def _status_text(page: Page) -> str:
    return page.locator(".o-head, .o-detail").first.inner_text()


def _no_real_errors(errors: list[str], *, skip: tuple[str, ...] = ()) -> None:
    real = [
        e
        for e in errors
        if "Content Security Policy" not in e
        and "Failed to load resource" not in e  # the browser's note for our 4xx answers
        and not any(s in e for s in skip)
    ]
    assert not real, real


def _bars(page: Page) -> dict[str, float]:
    """Positions of the sticky action bar, the portal bottom bar and the last content block."""
    return page.evaluate(
        """() => {
        window.scrollTo(0, document.documentElement.scrollHeight);
        const rect = (sel) => { const e = document.querySelector(sel);
          if (!e) return null; const r = e.getBoundingClientRect();
          return {top: r.top, bottom: r.bottom, height: r.height}; };
        const secs = [...document.querySelectorAll('.o-sec, .o-banner, .o-head')]
          .filter((e) => e.getBoundingClientRect().height > 0);
        const last = Math.max(...secs.map((e) => e.getBoundingClientRect().bottom));
        return {sticky: rect('.o-sticky'), bottom: rect('.p-bottom'), content: last,
                vh: window.innerHeight};
    }"""
    )


def _assert_no_overlap(page: Page) -> None:
    b = _bars(page)
    assert b["sticky"] and b["bottom"], b
    assert b["bottom"]["height"] > 30, f"portal bottom bar hidden? {b}"
    assert b["sticky"]["bottom"] <= b["bottom"]["top"] + 0.5, f"sticky overlaps bottom bar: {b}"
    assert b["content"] <= b["sticky"]["top"] + 0.5, f"sticky covers the last content: {b}"


def _count(text: str) -> int:
    m = re.search(r"\d+", text.split("·")[-1])
    assert m, text
    return int(m.group(0))


# --- T47: a staff day ---------------------------------------------------------------------------


def test_t47_staff_day_on_a_phone(new_context, e2e_base_url: str, day: dict[str, Any]) -> None:
    base = e2e_base_url
    page, errors = _staff_page(new_context, base)

    # 1. Home: "To confirm" card -> the filtered list -> the C order
    _open(page, base, "/portal/")
    to_confirm = page.locator("a.o-card[href*='f=to_confirm']")
    assert int(to_confirm.locator(".o-card-n").inner_text()) >= 1
    _go(page, to_confirm)
    assert "f=to_confirm" in page.url
    row = page.locator(f"a[href='/portal/orders/{day['c_new']}/']")
    expect(row.first).to_be_visible()
    _go(page, row)

    # 2. Confirm from the sticky bar (no overlap with the portal bottom bar at 360 px)
    sticky = page.locator(".o-sticky .o-sticky-btn")
    expect(sticky).to_have_text(re.compile("Confirm"))
    _assert_no_overlap(page)
    page.screenshot(path=".x/.tmp/e2e/p8-t47-detail-new-360.png", full_page=True)
    _go(page, sticky)
    assert "Confirmed" in _status_text(page), _status_text(page)
    expect(page.locator(".p-messages li").first).to_be_visible()
    expect(page.locator(".o-sticky .o-sticky-btn")).to_have_text(re.compile("Out for delivery"))
    _assert_no_overlap(page)

    # Home "To collect" before the cash is taken
    _open(page, base, "/portal/")
    due_card = page.locator("a.o-card[href*='f=due']")
    due_before = _count(due_card.locator(".o-card-t").inner_text())

    # 3. Deliveries: Out for delivery -> Collect cash & deliver
    _open(page, base, "/portal/deliveries/")
    card = page.locator(f"#o-{day['c_new']}")
    expect(card).to_be_visible()
    card.locator("input[type=checkbox]").check()
    _go(page, page.locator("#out-form button[type=submit]"))
    card = page.locator(f"#o-{day['c_new']}")
    expect(card.locator(".p-pill", has_text="Out for delivery")).to_be_visible()
    collect = card.locator("form.sa-form button.btn-primary")
    expect(collect).to_have_text(re.compile(r"Collect .*& deliver"))
    assert card.locator("select[name=method]").input_value() == "cash"
    page.wait_for_timeout(350)  # the toast enters at scale(.98) for .26s: measure after it settles
    found = page.evaluate(CHECK_JS, limits(WIDTH, portal=True))  # collect form + out-for-delivery
    assert not found, found
    _go(page, collect)
    assert page.locator(f"#o-{day['c_new']}").count() == 0, "delivered order still on the route"
    assert _flash(page), "no message after collect"
    _open(page, base, "/portal/")
    due_after = _count(page.locator("a.o-card[href*='f=due']").locator(".o-card-t").inner_text())
    assert due_after == due_before - 1, (due_before, due_after)
    _detail(page, base, day["c_new"])
    assert "Delivered" in _status_text(page)

    # 4. Standard order: ship without a number (error), then BRT + number
    _detail(page, base, day["standard_conf"])
    sticky = page.locator(".o-sticky .o-sticky-btn")
    expect(sticky).to_have_text(re.compile("Ship"))
    _assert_no_overlap(page)
    form = page.locator("#act-ship")
    form.locator("select[name=carrier]").select_option(label="BRT")
    # an empty number: lift the browser's `required` so the server answers (the server is the guard)
    page.evaluate(
        "document.querySelector('#act-ship input[name=tracking_number]').required = false"
    )
    _go(page, form.locator("button[type=submit]"))
    assert "Confirmed" in _status_text(page), "a refused ship must leave the order Confirmed"
    problem = page.locator(".p-messages li, [role=alert], .o-error, .p-alert").all_inner_texts()
    assert any(t.strip() for t in problem), "no error shown for a missing tracking number"
    page.screenshot(path=".x/.tmp/e2e/p8-t47-ship-error-360.png", full_page=True)
    form = page.locator("#act-ship")
    form.locator("select[name=carrier]").select_option(label="BRT")
    form.locator("input[name=tracking_number]").fill("BRT123456789")
    _go(page, form.locator("button[type=submit]"))
    assert "Shipped" in _status_text(page), _status_text(page)
    shipment = page.locator("#shipment")
    expect(shipment).to_contain_text("BRT123456789")
    expect(shipment.locator("a[href*='BRT123456789']")).to_be_visible()
    # the customer's own page (guest grant link) shows the tracking
    customer = new_context(360).new_page()
    customer.goto(f"{base}{day['standard_track']}", wait_until="networkidle")
    assert "BRT123456789" in customer.content(), "customer order page shows no tracking number"

    # 5. Pickup: Ready, wrong PIN (message), right PIN -> Delivered
    _detail(page, base, day["pickup_conf"])
    _go(page, page.locator(".o-sticky .o-sticky-btn"))
    assert "Ready for pickup" in _status_text(page), _status_text(page)
    deliver = page.locator("#act-deliver")
    expect(deliver).to_be_visible()
    wrong = "000000" if day["pickup_pin"] != "000000" else "111111"
    deliver.locator("input[name=pin]").fill(wrong)
    _go(page, deliver.locator("button[type=submit]"))
    assert re.search("PIN", _flash(page) or page.locator("[role=alert]").inner_text()), _flash(page)
    assert "Delivered" not in _status_text(page)
    page.locator("#act-deliver input[name=pin]").fill(day["pickup_pin"])
    _go(page, page.locator("#act-deliver button[type=submit]"))
    assert "Delivered" in _status_text(page), _status_text(page)

    # 6. Cancel requests: decline (banner gone), approve (Cancelled)
    _detail(page, base, day["cancel_decline"])
    banner = page.locator("#request")
    expect(banner).to_be_visible()
    banner.locator("input[name=reason]").fill("Already packed")
    _go(page, banner.get_by_role("button", name="Decline"))
    assert page.locator("#request").count() == 0, "the request banner is still there"
    _detail(page, base, day["cancel_approve"])
    _go(page, page.locator("#request").get_by_role("button", name=re.compile("Approve")))
    assert "Cancelled" in _status_text(page), _status_text(page)

    # 7. Counter sale: two items, total updates, complete, done page, receipt
    _open(page, base, "/portal/counter-sale/")
    total = page.locator("#sale-total")
    assert re.search(r"0[.,]00", total.inner_text())
    search = page.locator("input[type=search][name=q]").first
    search.fill(day["rosa"])
    chip = page.locator("#find-results .sa-chip", has_text=day["rosa"])
    chip.first.wait_for()
    _tap(page, chip)
    expect(page.locator("#ticket .sa-line", has_text=day["rosa"])).to_be_visible()
    expect(total).to_have_text(re.compile(r"25[.,]00"))
    search.fill(day["vaso"])
    chip = page.locator("#find-results .sa-chip", has_text=day["vaso"])
    chip.first.wait_for()
    _tap(page, chip)
    expect(page.locator("#ticket .sa-line")).to_have_count(2)
    expect(total).to_have_text(re.compile(r"37[.,]50"))
    page.screenshot(path=".x/.tmp/e2e/p8-t47-counter-360.png", full_page=True)
    found = page.evaluate(CHECK_JS, limits(WIDTH, portal=True))  # the ticket with two lines
    assert not found, found
    _go(page, page.locator("button.sa-complete"))
    expect(page.locator(".sa-done")).to_contain_text(re.compile(r"37[.,]50"))
    number = page.locator(".sa-done-num").inner_text().strip()
    done_url = page.url
    _tap(page, page.get_by_role("link", name=re.compile("Receipt")))
    # plan-025 change 1: the receipt opens in the report modal over the done page
    expect(page.locator("#report-modal [data-state=ready]")).to_have_count(1, timeout=20000)
    expect(page.frame_locator("#rm-frame").locator(".r-doc")).to_contain_text(number)
    assert page.url == done_url
    page.keyboard.press("Escape")
    expect(page.locator("#report-modal[open]")).to_have_count(0)
    problems = page.evaluate(CHECK_JS, limits(WIDTH, portal=True))
    assert not problems, problems

    # 8. Record payment: pick the order, pay part, balance moves; an old form is refused
    _open(page, base, "/portal/record-payment/")
    pick = page.locator(".sa-row", has_text=day["express_conf"])
    expect(pick).to_be_visible()
    _go(page, pick)
    pay = page.locator("details#pay")
    if pay.get_attribute("open") is None:
        pay.locator("summary").click()
    before = page.locator("#pay .o-small").first.inner_text()
    old = page.context.new_page()  # a second tab keeps the old form
    old.goto(page.url, wait_until="networkidle")
    if old.locator("details#pay").get_attribute("open") is None:
        old.locator("details#pay summary").click()
    pay.locator("input[name=amount]").fill("10.00")
    _go(page, pay.locator("button[type=submit]"))
    assert _flash(page), "no message after Record payment"
    page.locator("details#pay summary").click()
    after = page.locator("#pay .o-small").first.inner_text()
    assert after != before, (before, after)
    old.locator("#pay input[name=amount]").fill("5.00")
    with page_change(old):
        old.locator("#pay button[type=submit]").click()
    old.wait_for_load_state("networkidle")
    assert re.search("chang|already|updated", _flash(old), re.I), _flash(old)
    old.screenshot(path=".x/.tmp/e2e/p8-t47-stale-360.png", full_page=True)
    # the staff counter sale logs `htmx:oobErrorNoTarget` (bug P8-1): it has its own test below
    _no_real_errors(errors, skip=("htmx:oobErrorNoTarget",))


def test_t47_staff_sees_no_profit_and_no_owner_pages(
    new_context, e2e_base_url: str, day: dict[str, Any]
) -> None:
    base = e2e_base_url
    page, _errors = _staff_page(new_context, base)
    for number in (day["counter"], day["express_conf"], day["cancelling"]):
        response = page.goto(f"{base}/portal/orders/{number}/", wait_until="networkidle")
        assert response and response.status == 200, (number, response and response.status)
        html = page.content()
        text = page.locator("main").inner_text()
        assert not re.search(r"\bProfit\b|\bCost\b", text), f"staff sees cost or profit on {number}"
        assert page.locator("#owner").count() == 0
        # the exact money panel link (the QR collect link /collect/ is allowed)
        assert f'href="/portal/payments/orders/{number}/"' not in html
    for path in (
        f"/portal/payments/orders/{day['cancelling']}/",
        "/portal/payments/review/",
        f"/portal/orders/{day['switch_c']}/owner/switch-to-c/",
        f"/portal/orders/{day['cancelling']}/owner/abort-cancel/",
    ):
        response = page.goto(f"{base}{path}", wait_until="networkidle")
        assert response and response.status == 403, (path, response and response.status)
    _open(page, base, "/portal/")
    assert page.locator("a[href*='/portal/payments/review/']").count() == 0
    expect(page.locator(".o-card-static")).to_have_count(0)  # no "Today's profit" tile


def test_counter_quote_logs_no_console_error_for_staff(
    new_context, e2e_base_url: str, day: dict[str, Any]
) -> None:
    """Bug P8-1: `_quote.html` sends an out-of-band swap for `#cust-results`, but that element
    exists only for the owner, so every quote answered to a staff user logs
    `htmx:oobErrorNoTarget` in the console."""
    base = e2e_base_url
    page, errors = _staff_page(new_context, base)
    _open(page, base, "/portal/counter-sale/")
    assert page.locator("#cust-results").count() == 0  # staff have no customer search
    page.locator("input[type=search][name=q]").first.fill(day["vaso"])
    chip = page.locator("#find-results .sa-chip", has_text=day["vaso"])
    chip.first.wait_for()
    _tap(page, chip)
    expect(page.locator("#ticket .sa-line")).to_have_count(1)
    _no_real_errors(errors)


def test_orders_and_sales_channel_tabs_change_in_place(
    new_context, e2e_base_url: str, day: dict[str, Any]
) -> None:
    """plan-022 AC1/AC2 + D0011: the All / Online / Counter control is a set of plain links, so a
    tap swaps the page without a reload (`window.__spa` survives) and the cards switch with it."""
    base = e2e_base_url
    page, errors = _staff_page(new_context, base)
    _open(page, base, "/portal/orders/")
    expect(page.locator("h1.p-h1")).to_contain_text("Orders & sales")
    expect(page.locator(".o-stats .s-stat.is-new")).to_have_count(1)  # the status cards
    page.evaluate("window.__spa = 1")
    with page_change(page):
        _tap(page, page.locator(".o-seg-b", has_text="Counter"))
    assert page.evaluate("window.__spa === 1"), "the Counter tab reloaded the page"
    assert "ch=store" in page.url
    expect(page.locator(".o-seg-b.on")).to_have_attribute("aria-current", "page")
    for key in ("today", "month", "cash", "card"):
        expect(page.locator(f".o-stats .s-stat.is-{key}")).to_have_count(1)
    expect(page.locator(".o-stats .s-stat.is-new")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    with page_change(page):
        _tap(page, page.locator(".o-seg-b", has_text="Online"))
    assert page.evaluate("window.__spa === 1"), "the Online tab reloaded the page"
    expect(page.locator(".o-stats .s-stat.is-new")).to_have_count(1)
    expect(page.locator(".o-stats .s-stat.is-cash")).to_have_count(0)
    _no_real_errors(errors)


def test_new_online_orders_badge(new_context, e2e_base_url: str, day: dict[str, Any]) -> None:
    """The Online segment polls its badge; a count shows without growing the tap target out of
    shape, and opening the tab clears it without a reload."""
    base = e2e_base_url
    page, errors = _staff_page(new_context, base)
    rewind_online_marker(STAFF_EMAIL)  # today's seeded online orders are "new" again
    _open(page, base, "/portal/orders/")
    online = page.locator(".o-seg-b", has_text="Online")
    poll = online.locator(".o-seg-new")
    expect(poll).to_have_attribute("hx-trigger", "every 60s")
    expect(poll).to_have_attribute("hx-get", "/portal/orders/online-badge/")
    expect(poll.locator(".o-badge")).to_have_text(re.compile(r"^([1-9]\d?|99\+)$"))
    box = online.bounding_box()
    assert box and box["width"] >= 44 and box["height"] >= 44, box
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.evaluate("window.__spa = 1")
    with page_change(page):
        _tap(page, online)
    assert page.evaluate("window.__spa === 1"), "the Online tab reloaded the page"
    expect(page.locator(".o-seg-b.on .o-seg-new")).to_have_count(1)
    expect(page.locator(".o-seg-b .o-badge")).to_have_count(0)
    _no_real_errors(errors)


def test_tax_free_add_and_validate_on_a_counter_sale(
    new_context, e2e_base_url: str, day: dict[str, Any]
) -> None:
    """plan-023: a counter sale over the Tax Free minimum gets a record (add) and then Validated,
    each a plain form that changes the page in place (`window.__spa` survives); the Counter list
    shows the TF badge and the Tax Free filter keeps the sale. The form number is new on every
    run (it is unique per operator)."""
    base = e2e_base_url
    page, errors = _staff_page(new_context, base)
    _open(page, base, "/portal/counter-sale/")
    search = page.locator("input[type=search][name=q]").first
    search.fill(day["rosa"])
    chip = page.locator("#find-results .sa-chip", has_text=day["rosa"])
    chip.first.wait_for()
    _tap(page, chip)
    # wait until htmx has settled the new ticket: a change fired before its listener is lost
    expect(page.locator("#ticket .sa-line", has_text=day["rosa"])).to_be_visible()
    expect(page.locator("#ticket.htmx-settling, #ticket .htmx-added")).to_have_count(0)
    qty = page.locator("#ticket input[name='qty[]']").first
    qty.fill("3")  # 3 x 25.00 = 75.00, over the 70.01 minimum
    qty.blur()
    expect(page.locator("#sale-total")).to_have_text(re.compile(r"75[.,]00"))
    _go(page, page.locator("button.sa-complete"))
    number = page.locator(".sa-done-num").inner_text().strip()

    _detail(page, base, number)
    page.evaluate("window.__spa = 1")
    card = page.locator("#taxfree")
    expect(card).to_be_visible()
    form_number = f"E2E-{uuid4().hex[:8].upper()}"
    card.locator("input[name=form_number]").fill(form_number)
    with page_change(page):
        _tap(page, card.get_by_role("button", name="Add Tax Free record"))
    assert page.evaluate("window.__spa === 1"), "adding the record reloaded the page"
    expect(page.locator("#taxfree")).to_contain_text(form_number)
    expect(page.locator("#taxfree .p-pill")).to_have_text("Issued")
    with page_change(page):
        _tap(page, page.locator("#taxfree").get_by_role("button", name="Mark as validated"))
    assert page.evaluate("window.__spa === 1"), "validating reloaded the page"
    expect(page.locator("#taxfree .p-pill")).to_have_text("Validated")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    _open(page, base, "/portal/orders/?ch=store&tf=1")
    row = page.locator(".o-srow", has_text=number)
    expect(row).to_have_count(1)
    expect(row.locator(".o-tf")).to_contain_text("Validated")
    _no_real_errors(errors)


# --- Owner --------------------------------------------------------------------------------------


def _owner_page(new_context, base: str, creds: tuple[str, str]) -> tuple[Page, list[str]]:
    page = new_context(WIDTH).new_page()
    errors = _watch_console(page)
    _login_as_owner(page, base, *creds)
    assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"
    return page, errors


def test_t47_owner_sees_profit_and_owner_actions(
    new_context, e2e_base_url: str, owner_credentials, day: dict[str, Any], english_owner
) -> None:
    base = e2e_base_url
    password = owner_credentials[1]
    page, errors = _owner_page(new_context, base, owner_credentials)

    # profit and the money panel link on a delivered order
    _detail(page, base, day["counter"])  # a counter sale has no own-order trouble and costs
    owner = page.locator("#owner")
    expect(owner).to_be_visible()
    assert re.search(r"Profit", owner.inner_text()), owner.inner_text()
    assert re.search("Cost", owner.inner_text()), owner.inner_text()
    expect(owner.locator(f"a[href='/portal/payments/orders/{day['counter']}/']")).to_be_visible()

    # Switch to pay-later: the password comes first (re-auth), then the reason page, then done
    _detail(page, base, day["switch_c"])
    link = page.locator(".o-owner-actions a", has_text="Switch to pay-later")
    expect(link).to_be_visible()
    # all of it in the order page's dialog, without leaving the page (owner 2026-12-29)
    dialog = page.locator("#pe-modal")
    url = page.url
    page.evaluate("window.__spa = 1")
    _tap(page, link)
    expect(dialog.locator("input[type=password]")).to_be_visible()
    assert page.locator("textarea[name=reason]").count() == 0  # the form comes after the password
    dialog.locator("input[type=password]").fill(password)
    dialog.locator("button[type=submit]").click()
    expect(dialog.locator("textarea[name=reason]")).to_be_visible()
    page.wait_for_timeout(600)  # the dialog's motion, for the picture
    page.screenshot(path=".x/.tmp/e2e/p8-owner-switch-360.png")
    dialog.locator("textarea[name=reason]").fill("Customer asked to pay on delivery")
    dialog.locator("button[type=submit]").click()
    expect(page.locator(".p-toast", has_text="The order is now pay-later.")).to_be_visible()
    assert page.url == url and page.evaluate("window.__spa") == 1  # no reload
    expect(dialog).to_be_hidden()
    meta = page.locator(".o-meta").inner_text()
    assert "Pay later" in meta and "Pay now" not in meta, meta
    expect(page.locator(".o-owner-actions a", has_text="Switch to pay-later")).to_have_count(0)

    # money panel: Refund cash on a Cancelling order -> Cancelled
    _detail(page, base, day["cancelling"])
    assert "Cancelling" in _status_text(page), _status_text(page)
    page.evaluate("window.__spa = 1")
    page.locator(f"#owner a[href='/portal/payments/orders/{day['cancelling']}/']").click()
    expect(dialog.locator(".pm-dlg")).to_be_visible()  # the password is still fresh
    refund = page.locator("form:has(input[value=manual_refund])")
    expect(refund.locator("input[name=amount]")).to_be_visible()  # open: money has to go back
    _tap(page, refund.locator("[data-pm-fld]:has([name=amount]) .pm-chip"))
    expect(refund.locator("input[name=amount]")).to_have_value("25.00")
    refund.locator("input[name=reason]").fill("E2E refund of a cancelled order")
    page.screenshot(path=".x/.tmp/e2e/p8-owner-refund-360.png")
    _tap(page, refund.locator("button[type=submit]"))
    expect(dialog.locator(".p-messages", has_text="The refund was recorded.")).to_be_visible()
    # closing the dialog brings the order page behind it up to date, without a reload
    dialog.locator("[data-pe-close]").first.click()
    expect(dialog).to_be_hidden()
    head = page.locator(".o-head, .o-detail").first
    expect(head).to_contain_text("Cancelled", use_inner_text=True)  # not hidden text
    assert page.evaluate("window.__spa") == 1
    assert "Cancelled" in _status_text(page), _status_text(page)
    _no_real_errors(errors)
