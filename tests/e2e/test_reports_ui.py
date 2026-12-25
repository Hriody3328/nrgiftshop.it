"""plan-025 reports in a real browser, 360 and 1280 px. The packing slip and the receipt open in the
report modal over the order page and the counter done page (change 1): the page and its URL stay.
The supplier ledger and the Tax Free list open in their viewer page in place (`window.__spa`,
D0011). Each shows its document in the frame, downloads as PDF and Excel, prints the frame, and says
so when the frame does not load.

The data is seeded by the ORM (`ops_seed.py`). Where the server cannot make a PDF (503, no Pango:
docs/ops/pdf-windows.md) everything else is checked and the test is then skipped with that reason.

    E2E_BASE_URL=http://localhost:8001 E2E_OWNER_PASSWORD=... \\
      .venv/Scripts/python -m pytest tests/e2e/test_reports_ui.py -m mobile -q
"""

import re
from pathlib import Path
from typing import Any

import pytest
from ops_seed import seed_day
from playwright.sync_api import Page, Route, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, FRAME_OVERFLOW_JS, _watch_console, limits
from test_spa_nav import click_menu, mark, same_document

pytestmark = pytest.mark.mobile

WIDTHS = [360, 1280]
NO_PDF = "the server answered 503 for a PDF (no PDF engine, see docs/ops/pdf-windows.md)"
VIEWER_TOOLS = ".rv-tools"
MODAL = "#report-modal"
MODAL_TOOLS = f"{MODAL} .rm-tools"
MODAL_FRAME_OVERFLOW_JS = FRAME_OVERFLOW_JS.replace("'r-frame'", "'rm-frame'")
# links and buttons of the open modal under 44 px (hidden ones have no box)
MODAL_TAPS_JS = """() => [...document.querySelectorAll('#report-modal a, #report-modal button')]
  .map((e) => [e, e.getBoundingClientRect()])
  .filter(([e, r]) => r.width > 0 && (r.width < 44 || r.height < 44))
  .map(([e, r]) => `${e.textContent.trim() || e.getAttribute('aria-label')} `
    + `${r.width}x${r.height}`)"""


@pytest.fixture(scope="module")
def day() -> dict[str, Any]:
    return seed_day()


# ---- helpers ------------------------------------------------------------------------------------


def _tap(page: Page, selector: str) -> None:
    loc = page.locator(selector).first
    loc.evaluate("e => e.scrollIntoView({block: 'center'})")  # clear of the fixed bottom bar
    if page.evaluate("'ontouchstart' in window"):
        loc.tap()
    else:
        loc.click()


def _go(page: Page, selector: str) -> None:
    """Tap a link or a button that changes the page, and check it changed in place."""
    with page_change(page):
        _tap(page, selector)
    assert same_document(page), f"{selector} reloaded the page"


def _menu(page: Page, base: str, width: int, href: str) -> None:
    """From Home, open a page of the Reports menu: the sidebar, or More on a phone."""
    page.goto(f"{base}/portal/", wait_until="networkidle")
    mark(page)
    with page_change(page):
        if width >= 1024:
            click_menu(page, href)
        else:
            _tap(page, ".p-bottom [data-sheet-open='more-sheet']")
            _tap(page, f"#more-sheet a.p-ms-tile[href='{href}']")
    assert same_document(page), f"{href} reloaded the page"


def _ready(page: Page, width: int, *texts: str) -> None:
    """The viewer shows its document: it holds `texts`, fits its frame and can be printed."""
    expect(page.locator(".rv[data-state=ready]")).to_have_count(1, timeout=20000)
    document = page.frame_locator("#r-frame").locator(".r-doc")
    for text in texts:
        expect(document).to_contain_text(text)
    expect(page.locator(".rv [data-print-frame]")).to_be_enabled()
    assert page.evaluate(FRAME_OVERFLOW_JS) <= 0, "horizontal scroll inside the frame"
    page.wait_for_timeout(300)  # the frame is sized to its content
    problems = page.evaluate(CHECK_JS, limits(width, portal=True))
    assert not problems, problems


def _open_modal(page: Page, selector: str) -> None:
    """Tap a report link: the modal opens over the page, which stays where it is."""
    url = page.url
    _tap(page, selector)
    expect(page.locator(f"{MODAL}[open]")).to_have_count(1)
    assert page.url == url and same_document(page), f"{selector} left the page"


def _modal_ready(page: Page, *texts: str) -> None:
    """The modal shows the document: it holds `texts`, fits the screen and can be printed."""
    box = page.locator(f"{MODAL} [data-report-modal-box][data-state=ready]")
    expect(box).to_have_count(1, timeout=20000)
    document = page.frame_locator("#rm-frame").locator(".r-doc")
    for text in texts:
        expect(document).to_contain_text(text)
    expect(page.locator(f"{MODAL} [data-print-frame]")).to_be_enabled()
    assert page.evaluate(MODAL_FRAME_OVERFLOW_JS) <= 0, "horizontal scroll inside the frame"
    page.wait_for_timeout(400)  # the open animation is over
    rect = page.locator(MODAL).bounding_box()
    view = page.viewport_size
    assert rect and rect["x"] >= 0 and rect["x"] + rect["width"] <= view["width"] + 0.5, rect
    assert rect["y"] >= 0 and rect["y"] + rect["height"] <= view["height"] + 0.5, rect
    small = page.evaluate(MODAL_TAPS_JS)
    assert not small, small


def _closes(page: Page, how: str) -> None:
    """Esc, the close button or a tap on the backdrop closes the modal; the frame goes, the page
    scrolls again and the focus is back on the link."""
    if how == "esc":
        page.keyboard.press("Escape")
    elif how == "esc-inside":  # the focus in the report (it runs no script of its own)
        page.frame_locator("#rm-frame").locator(".r-doc h1").first.click()
        page.keyboard.press("Escape")
    elif how == "x":
        _tap(page, f"{MODAL} [data-rm-close]")
    else:  # the backdrop: above the sheet on a phone, beside the panel on a desktop
        page.mouse.click(4, 4)
    expect(page.locator(f"{MODAL}[open]")).to_have_count(0)
    expect(page.locator("#rm-frame")).to_have_count(0)
    assert not page.evaluate("document.documentElement.classList.contains('rm-lock')")
    assert page.evaluate("document.activeElement.matches('a[data-report-modal]')"), how


def _save(page: Page, selector: str) -> str:
    """Tap a download link: a file arrives and the page stays. Returns its name."""
    url = page.url
    with page.expect_download() as download:
        _tap(page, selector)
    assert Path(download.value.path()).stat().st_size > 0
    assert page.url == url and same_document(page), "the download left the page"
    return download.value.suggested_filename


def _downloads(page: Page, base: str, stem: str, tools: str = VIEWER_TOOLS) -> bool:
    """Excel and PDF are saved under `stem` (a regex). False: the server cannot make a PDF."""
    excel = _save(page, f"{tools} a[href*='.xlsx']")
    assert re.fullmatch(rf"{stem}\.xlsx", excel), excel
    href = page.locator(f"{tools} a[href*='.pdf']").get_attribute("href")
    answer = page.request.get(f"{base}{href}")
    if answer.status == 503:
        return False
    assert answer.status == 200 and answer.body().startswith(b"%PDF"), answer.status
    pdf = _save(page, f"{tools} a[href*='.pdf']")
    assert re.fullmatch(rf"{stem}\.pdf", pdf), pdf
    return True


def _print(page: Page, frame_id: str = "r-frame", button: str = ".rv [data-print-frame]") -> None:
    """Print prints the frame, not the portal page (the frame's print is replaced from outside)."""
    page.evaluate(
        """(id) => {
        window.__printed = 0;
        const frame = document.getElementById(id).contentWindow;
        frame.print = () => { window.__printed += 1; };
    }""",
        frame_id,
    )
    _tap(page, button)
    assert page.evaluate("window.__printed") == 1, "the frame was not printed"


# ---- flows --------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_packing_slip_from_the_order(make_page, e2e_base_url, day, width: int) -> None:
    number = day["express_conf"]
    page = make_page(width, 800)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/orders/{number}/", wait_until="networkidle")
    mark(page)
    slip = f"a[data-report-modal][href='/portal/orders/{number}/slip/']"
    receipt = f"a[data-report-modal][href='/portal/orders/{number}/receipt/']"
    _open_modal(page, slip)
    _modal_ready(page, number)
    pdf = _downloads(page, e2e_base_url, f"packing-slip-{number}", MODAL_TOOLS)
    _print(page, "rm-frame", f"{MODAL} [data-print-frame]")
    _closes(page, "esc")
    _open_modal(page, receipt)  # the same modal, another report
    _modal_ready(page, number, "Receipt")
    _closes(page, "esc-inside")
    _open_modal(page, receipt)
    _modal_ready(page, number)
    _closes(page, "x")
    _open_modal(page, slip)
    _modal_ready(page, number)
    _closes(page, "backdrop")
    assert page.url.endswith(f"/portal/orders/{number}/") and same_document(page), page.url
    assert not errors, errors
    if not pdf:
        pytest.skip(NO_PDF)


@pytest.mark.parametrize("width", WIDTHS)
def test_receipt_from_the_counter_done_page(make_page, e2e_base_url, day, width: int) -> None:
    number = day["counter"]
    page = make_page(width, 800)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/counter-sale/done/{number}/", wait_until="networkidle")
    mark(page)
    _open_modal(page, f"a[data-report-modal][href='/portal/orders/{number}/receipt/']")
    _modal_ready(page, number)
    pdf = _downloads(page, e2e_base_url, f"receipt-{number}", MODAL_TOOLS)
    _closes(page, "x")
    assert not errors, errors
    if not pdf:
        pytest.skip(NO_PDF)


@pytest.mark.parametrize("width", WIDTHS)
def test_supplier_ledger_from_the_menu(make_page, e2e_base_url, day, width: int) -> None:
    sid, name = day["supplier_id"], day["supplier"]
    page = make_page(width, 800)
    errors = _watch_console(page)
    _menu(page, e2e_base_url, width, "/portal/reports/supplier-ledger/")
    page.fill("input[type=search][name=q]", name)
    with page_change(page):  # the button is hidden with JS: Enter sends the search
        page.press("input[type=search][name=q]", "Enter")
    _go(page, f"a.s-plink[href='/portal/suppliers/{sid}/ledger/']")
    _ready(page, width, name)

    # From = today, applied in place (the date picker keeps the native input as the value)
    today = page.evaluate("() => new Date().toLocaleDateString('sv-SE')")
    page.evaluate(
        """(day) => {
        const input = document.getElementById('l-from');
        input.value = day;
        input.dispatchEvent(new Event('change', { bubbles: true }));
    }""",
        today,
    )
    _go(page, ".s-ledger-acts button[type=submit]")
    _ready(page, width, name)
    assert f"from={today}" in (page.locator("#r-frame").get_attribute("src") or "")
    pdf = _downloads(page, e2e_base_url, rf"supplier-ledger-{sid}-\d{{8}}")
    assert not errors, errors
    if not pdf:
        pytest.skip(NO_PDF)


@pytest.mark.parametrize("width", WIDTHS)
def test_tax_free_month_from_the_menu(make_page, e2e_base_url, day, width: int) -> None:
    page = make_page(width, 800)
    errors = _watch_console(page)
    _menu(page, e2e_base_url, width, "/portal/orders/tax-free/")
    _ready(page, width, day["tax_free"])
    month = page.locator(".or-month-k").inner_text()

    _go(page, ".or-month a[aria-label='Previous month']")
    assert "month=" in page.url, page.url
    expect(page.locator(".or-month-k")).not_to_have_text(month)
    _ready(page, width)

    # a month before the shop existed has no records
    page.goto(f"{e2e_base_url}/portal/orders/tax-free/?month=2001-01", wait_until="networkidle")
    _ready(page, width, "No Tax Free records in January 2001")
    assert not errors, errors


@pytest.mark.parametrize("width", WIDTHS)
def test_a_frame_that_does_not_load_offers_a_reload(
    make_page, e2e_base_url, day, width: int
) -> None:
    page = make_page(width, 800)

    def broken(route: Route) -> None:
        route.fulfill(status=500, content_type="text/html", body="x")

    page.route("**/slip/doc/**", broken)
    page.goto(f"{e2e_base_url}/portal/orders/{day['express_conf']}/slip/", wait_until="networkidle")
    expect(page.locator(".rv[data-state=error]")).to_have_count(1, timeout=25000)
    expect(page.locator(".rv-error")).to_be_visible()
    expect(page.get_by_role("link", name="Reload page")).to_be_visible()
    expect(page.locator(".rv [data-print-frame]")).to_be_disabled()

    # the same in the modal: the error offers the viewer page
    number = day["express_conf"]
    page.goto(f"{e2e_base_url}/portal/orders/{number}/", wait_until="networkidle")
    mark(page)
    _open_modal(page, f"a[data-report-modal][href='/portal/orders/{number}/slip/']")
    expect(page.locator(f"{MODAL} [data-state=error]")).to_have_count(1, timeout=25000)
    again = page.locator(f"{MODAL} [data-rm-page]")
    expect(again).to_be_visible()
    assert again.get_attribute("href") == f"/portal/orders/{number}/slip/"
    expect(page.locator(f"{MODAL} [data-print-frame]")).to_be_disabled()
    _closes(page, "esc")


@pytest.mark.parametrize("width", WIDTHS)
def test_every_viewer_loads_directly(make_page, e2e_base_url, day, width: int) -> None:
    page = make_page(width, 800)
    errors = _watch_console(page)
    for path, text in (
        (f"/portal/orders/{day['express_conf']}/slip/", day["express_conf"]),
        (f"/portal/orders/{day['counter']}/receipt/", day["counter"]),
        (f"/portal/suppliers/{day['supplier_id']}/ledger/", day["supplier"]),
        ("/portal/orders/tax-free/", day["tax_free"]),
    ):
        page.goto(f"{e2e_base_url}{path}", wait_until="networkidle")
        _ready(page, width, text)
    assert not errors, errors
