"""Stock, purchases and suppliers in a real browser (plan-004 E1-E5).

E1 layout of every new page at 360 / 390 / 768 / 1280 px. E2 a two-line purchase typed on a phone.
E3 a double tap on Save books one purchase. E4 the last supplier is pre-selected, quick add of a
supplier, supplier pages. E5 a staff user sees no money.

Repeatable (M8): every test makes its own `ZZE2E<ms>` products (through the services, in a
subprocess on the e2e database), asserts deltas, and deactivates them in `finally` (a product with
lots cannot be deleted). Demo products are never purchased. The staff user is created the same way.

Needs a running server with the e2e database and an owner (see conftest.py):

    E2E_BASE_URL=http://localhost:8001 uv run pytest tests/e2e/test_stock_ui.py \\
      -m mobile --browser-channel chrome -q
"""

import json
import os
import re
import subprocess
import sys
import textwrap
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect
from test_mobile_layout import CHECK_JS, WIDTHS, _login_as_owner, _watch_console, limits

pytestmark = pytest.mark.mobile

ROOT = Path(__file__).resolve().parents[2]
HEIGHT = 800
MONEY_55 = r"55[.,]00"

_PRELUDE = """
import django, json
django.setup()
from decimal import Decimal
from datetime import date
from uuid import uuid4
from apps.accounts.models import Role, User
from apps.catalogue.models import Category, Product, Variant
from apps.catalogue.services import options, products, variants
from apps.stock.models import Supplier
from apps.stock.services import purchases, suppliers
owner = User.objects.filter(role=Role.OWNER, is_active=True).order_by("id").first()
"""


def _orm(code: str) -> Any:
    """Run `code` on the e2e database; its last `print(json.dumps(...))` is the result."""
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": str(ROOT / ".x" / ".tmp"),
    }
    script = _PRELUDE + textwrap.dedent(code)
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-1500:]
    lines = [ln for ln in done.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1]) if lines else None


def _stamp() -> str:
    return f"ZZE2E{int(time.time() * 1000) % 10**9}"


def seed_products(stamp: str) -> dict[str, Any]:
    """`<stamp> Rosa` (one variant, 10 EUR) and `<stamp> Vaso` (colour Rosso / Blu, 12.50 EUR)."""
    return _orm(f"""
        cat = Category.objects.order_by("id").first()
        rosa = products.create_product(
            actor=owner, category=cat, name_it="{stamp} Rosa", price=Decimal("10.00"))
        vaso = products.create_product(
            actor=owner, category=cat, name_it="{stamp} Vaso", price=Decimal("12.50"))
        options.add_option(vaso, actor=owner, name_it="Colore", values=["Rosso", "Blu"])
        variants.generate_variants(vaso, actor=owner)
        print(json.dumps({{
            "rosa": rosa.pk,
            "rosa_variant": Variant.objects.get(product=rosa).pk,
            "vaso": vaso.pk,
            "vaso_variants": list(
                Variant.objects.filter(product=vaso).order_by("id").values_list("pk", flat=True)),
        }}))
    """)


def retire_products(*product_ids: int) -> None:
    ids = list(product_ids)
    _orm(f"""
        for p in Product.objects.filter(pk__in={ids}):
            products.set_product_active(p, False, actor=owner)
        print("null")
    """)


def seed_purchase(variant_id: int, qty: int = 4, cost: str = "10.00") -> int:
    return _orm(f"""
        p, _ = purchases.receive_purchase(
            actor=owner, entry_key=uuid4(), supplier_id=None, date=date.today(),
            invoice_ref="E2E-{uuid.uuid4().hex[:6]}",
            lines=[purchases.LineInput({variant_id}, {qty}, Decimal("{cost}"))])
        print(json.dumps(p.pk))
    """)


def seed_supplier(name: str) -> int:
    return _orm(f"""
        s = suppliers.create_supplier(actor=owner, name="{name}")
        print(json.dumps(s.pk))
    """)


def retire_suppliers(*names: str) -> None:
    wanted = list(names)
    _orm(f"""
        for s in Supplier.objects.filter(name__in={wanted}):
            suppliers.set_supplier_active(s.pk, False, actor=owner)
        print("null")
    """)


def seed_staff(email: str, password: str) -> None:
    _orm(f"""
        from apps.accounts import services as acc
        acc.create_staff("{email}", "{password}", full_name="E2E Stock Staff")
        print("null")
    """)


def retire_staff(email: str) -> None:
    _orm(f"""
        User.objects.filter(email="{email}").update(is_active=False)
        print("null")
    """)


@pytest.fixture
def new_page(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        return context.new_page()

    yield _make
    for context in contexts:
        context.close()


@pytest.fixture
def owner(new_page, e2e_base_url: str, owner_credentials):
    def _make(width: int = 360) -> Page:
        page = new_page(width)
        _login_as_owner(page, e2e_base_url, *owner_credentials)
        assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"
        return page

    return _make


@pytest.fixture
def stock_data() -> Iterator[dict[str, Any]]:
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])


@pytest.fixture(scope="module")
def layout_data() -> Iterator[dict[str, Any]]:
    """One set of rows for the layout matrix: products, a purchase and a supplier."""
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data["supplier"] = seed_supplier(f"{stamp} Fornitore")
    data["purchase"] = seed_purchase(data["rosa_variant"])
    try:
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


def _tap(page: Page, selector: str) -> None:
    loc = page.locator(selector).first
    if page.evaluate("'ontouchstart' in window"):
        loc.tap()
    else:
        loc.click()


def _only_real_errors(errors: list[str]) -> list[str]:
    """422 / 409 answers are the forms' normal way to say 'fix this'; they log a console line."""
    return [e for e in errors if "Content Security Policy" not in e and "422" not in e]


def _number(text: str) -> int:
    match = re.search(r"\d+", text)
    assert match, text
    return int(match.group(0))


def _pick(page: Page, search: str, name: str, label: str | None = None) -> None:
    """Open the find sheet, search, tap a single-variant product or a variant chip."""
    _tap(page, "[data-pfind-open]")
    sheet = page.locator("#pfind")
    expect(sheet).to_be_visible()
    page.fill("[data-pfind-input]", search)
    item = page.locator("#pfind-results .s-find-item", has_text=name)
    item.first.wait_for()
    if label is None:
        _tap_el(page, item.first.locator("button[data-pfind-pick]").first)
    else:
        _tap_el(page, item.first.locator("button.s-vchip", has_text=label).first)
    expect(sheet).to_be_hidden()


def _tap_el(page: Page, loc: Any) -> None:
    if page.evaluate("'ontouchstart' in window"):
        loc.tap()
    else:
        loc.click()


def _available(page: Page, base: str, variant_id: int) -> int:
    page.goto(f"{base}/portal/stock/v/{variant_id}/", wait_until="networkidle")
    return _number(page.locator(".s-tile-main .s-tile-n").inner_text())


def _page_problems(page: Page, width: int, errors: list[str]) -> list[str]:
    return page.evaluate(CHECK_JS, limits(width, portal=True)) + _only_real_errors(errors)


# ---- E1 layout --------------------------------------------------------------------------------

LAYOUT_PAGES = [
    "/portal/stock/",
    "/portal/stock/?show=low",
    "STOCK_CARD",
    "STOCK_MOVES",
    "/portal/purchases/",
    "/portal/purchases/new/",
    "PURCHASE_DETAIL",
    "PURCHASE_EDIT",
    "PURCHASE_VOID",
    "/portal/suppliers/",
    "/portal/suppliers/new/",
    "SUPPLIER_EDIT",
]


def _resolve(path: str, data: dict[str, Any]) -> str:
    return {
        "STOCK_CARD": f"/portal/stock/v/{data['rosa_variant']}/",
        "STOCK_MOVES": f"/portal/stock/v/{data['rosa_variant']}/movements/",
        "PURCHASE_DETAIL": f"/portal/purchases/{data['purchase']}/",
        "PURCHASE_EDIT": f"/portal/purchases/{data['purchase']}/edit/",
        "PURCHASE_VOID": f"/portal/purchases/{data['purchase']}/void/",
        "SUPPLIER_EDIT": f"/portal/suppliers/{data['supplier']}/",
    }.get(path, path)


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("path", LAYOUT_PAGES)
def test_e1_stock_pages_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, layout_data, path: str, width: int
) -> None:
    page = owner(width)
    errors = _watch_console(page)
    target = _resolve(path, layout_data)
    response = page.goto(f"{e2e_base_url}{target}", wait_until="networkidle")
    assert response is not None
    assert response.status == 200, f"{target} answered {response.status}"
    slug = re.sub(r"[^a-z0-9]+", "_", target.strip("/").lower())
    page.screenshot(path=str(screenshot_dir / f"stock-{slug}-{width}.png"), full_page=True)
    problems = _page_problems(page, width, errors)
    assert not problems, f"{target} @ {width}px:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("width", WIDTHS)
def test_e1_find_sheet_and_quick_supplier_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, layout_data, width: int
) -> None:
    page = owner(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/purchases/new/", wait_until="networkidle")
    _tap(page, "[data-pfind-open]")
    page.fill("[data-pfind-input]", layout_data["stamp"])
    page.locator("#pfind-results .s-find-item", has_text="Vaso").first.wait_for()
    page.screenshot(path=str(screenshot_dir / f"stock-find-sheet-{width}.png"))
    problems = _page_problems(page, width, errors)
    assert not problems, f"find sheet @ {width}px:\n  " + "\n  ".join(problems)
    page.keyboard.press("Escape")
    _tap(page, "[data-quick-open]")
    expect(page.locator("#supplier-quick")).to_be_visible()
    page.screenshot(path=str(screenshot_dir / f"stock-quick-sheet-{width}.png"))
    problems = _page_problems(page, width, errors)
    assert not problems, f"quick sheet @ {width}px:\n  " + "\n  ".join(problems)


# ---- E2 two-line purchase on a phone ----------------------------------------------------------


def test_e2_purchase_on_a_phone_books_stock_and_total(
    owner, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    stamp = stock_data["stamp"]
    rosa_v = stock_data["rosa_variant"]
    rosso_v, blu_v = stock_data["vaso_variants"]
    page = owner(360)
    errors = _watch_console(page)
    before_rosa = _available(page, e2e_base_url, rosa_v)
    before_blu = _available(page, e2e_base_url, blu_v)

    page.goto(f"{e2e_base_url}/portal/stock/", wait_until="networkidle")
    _tap(page, "a[href='/portal/purchases/new/']")  # the + New purchase button
    page.wait_for_url(re.compile(r"/portal/purchases/new/"))
    page.wait_for_load_state("networkidle")

    # single-variant result: one tap adds the line (no variant step), qty 3, rate 10,00
    _pick(page, f"{stamp} Ros", f"{stamp} Rosa")
    line = page.locator("#pl-lines [data-line]")
    expect(line).to_have_count(1)
    expect(line.first.locator("[data-qty]")).to_be_focused()
    page.keyboard.type("3")  # the quantity is selected on focus, so typing replaces the 1
    expect(line.first.locator("[data-qty]")).to_have_value("3")
    page.keyboard.press("Enter")  # qty -> rate
    expect(line.first.locator("[data-rate]")).to_be_focused()
    page.keyboard.type("10,00")
    page.keyboard.press("Enter")  # rate -> the find sheet opens for the next product
    expect(page.locator("#pfind")).to_be_visible()
    expect(page.locator("[data-pfind-input]")).to_be_focused()

    # multi-variant product: one chip per variant; pick Blu, stepper + to qty 2, rate 12.50
    page.fill("[data-pfind-input]", f"{stamp} Vas")
    item = page.locator("#pfind-results .s-find-item", has_text=f"{stamp} Vaso")
    item.first.wait_for()
    assert item.first.locator("button.s-vchip").count() == 2
    chip = item.first.locator("button.s-vchip", has_text="Blu").first
    assert chip.bounding_box()["height"] >= 44
    _tap_el(page, chip)
    expect(page.locator("#pfind")).to_be_hidden()
    expect(line).to_have_count(2)
    second = line.nth(1)
    expect(second.locator("[data-qty]")).to_have_value("1")
    _tap_el(page, second.locator("[data-step='1']"))
    expect(second.locator("[data-qty]")).to_have_value("2")
    second.locator("[data-rate]").fill("12.50")

    # a second tap on the same product adds no second line (it focuses the existing one)
    _pick(page, f"{stamp} Vas", f"{stamp} Vaso", "Blu")
    expect(line).to_have_count(2)

    expect(page.locator("[data-grand-total]")).to_contain_text(re.compile(MONEY_55))
    _tap(page, "button.s-save")
    page.wait_for_url(re.compile(r"/portal/purchases/\d+/$"))
    page.wait_for_load_state("networkidle")
    assert re.search(r"Saved|Salvat", page.locator(".p-messages").inner_text()), page.url
    assert re.search(MONEY_55, page.locator(".s-total").inner_text())
    assert page.locator("li.s-lot").count() == 2

    assert _available(page, e2e_base_url, rosa_v) == before_rosa + 3
    assert _available(page, e2e_base_url, blu_v) == before_blu + 2
    assert _available(page, e2e_base_url, rosso_v) == 0
    # the stock list shows the new counters, searchable by the unique stamp
    page.goto(f"{e2e_base_url}/portal/stock/?q={stamp}", wait_until="networkidle")
    row = page.locator("li.s-row", has_text=f"{stamp} Rosa")
    assert _number(row.locator(".s-big").inner_text()) == before_rosa + 3
    assert not _only_real_errors(errors), errors


# ---- E3 double tap ----------------------------------------------------------------------------


def test_e3_double_tap_on_save_books_one_purchase(
    owner, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    stamp = stock_data["stamp"]
    rosa_v = stock_data["rosa_variant"]
    page = owner(360)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/purchases/new/", wait_until="networkidle")
    _pick(page, f"{stamp} Ros", f"{stamp} Rosa")
    line = page.locator("#pl-lines [data-line]").first
    line.locator("[data-qty]").fill("2")
    line.locator("[data-rate]").fill("10")
    # two clicks in the same task: both submit the same entry key
    page.evaluate("""() => {
        const b = document.querySelector('button.s-save');
        b.click(); b.click();
    }""")
    page.wait_for_url(re.compile(r"/portal/purchases/\d+/$"))
    page.wait_for_load_state("networkidle")
    assert _available(page, e2e_base_url, rosa_v) == 2
    page.goto(f"{e2e_base_url}/portal/purchases/?q={stamp}", wait_until="networkidle")
    assert page.locator("li.s-prow").count() == 1
    assert not _only_real_errors(errors), errors


# ---- E4 last supplier, quick add, supplier pages ----------------------------------------------


def test_e4_last_supplier_quick_add_and_supplier_pages(
    owner, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    stamp = stock_data["stamp"]
    name = f"{stamp} Quick Srl"
    page_name = f"{stamp} Pagina Srl"
    page = owner(360)
    errors = _watch_console(page)
    try:
        page.goto(f"{e2e_base_url}/portal/purchases/new/", wait_until="networkidle")
        # quick add inside the form: the new supplier is selected
        _tap(page, "[data-quick-open]")
        expect(page.locator("#supplier-quick")).to_be_visible()
        page.fill("#quick-name", name)
        page.keyboard.press("Enter")
        expect(page.locator("#supplier-quick")).to_be_hidden()
        selected = page.locator("#supplier-select option:checked")
        assert selected.inner_text().strip() == name

        # book a purchase with it
        _pick(page, f"{stamp} Ros", f"{stamp} Rosa")
        line = page.locator("#pl-lines [data-line]").first
        line.locator("[data-rate]").fill("9,50")
        _tap(page, "button.s-save")
        page.wait_for_url(re.compile(r"/portal/purchases/\d+/$"))
        page.wait_for_load_state("networkidle")
        assert name in page.locator(".s-info").inner_text()

        # the next purchase pre-selects the last supplier
        page.goto(f"{e2e_base_url}/portal/purchases/new/", wait_until="networkidle")
        assert page.locator("#supplier-select option:checked").inner_text().strip() == name

        # an empty quick name is refused in the sheet, which stays open
        _tap(page, "[data-quick-open]")
        page.evaluate("document.querySelector('#supplier-quick form').noValidate = true")
        page.fill("#quick-name", "")
        page.locator("#supplier-quick button[type='submit']").tap()
        expect(page.locator("#supplier-quick .err")).to_be_visible()
        expect(page.locator("#supplier-quick")).to_be_visible()

        # supplier pages: list shows it with a purchase count; create and edit one
        page.goto(f"{e2e_base_url}/portal/suppliers/?q={stamp}", wait_until="networkidle")
        row = page.locator("li.s-srow", has_text=name)
        assert row.count() == 1
        assert re.search(r"1 purchase|1 acquist", row.inner_text())
        page.goto(f"{e2e_base_url}/portal/suppliers/new/", wait_until="networkidle")
        page.fill("#id_name", page_name)
        page.fill("#id_phone", "+39 06 1234567")
        _tap(page, "button.s-save")
        page.wait_for_url(re.compile(r"/portal/suppliers/(\?.*)?$"))
        page.wait_for_load_state("networkidle")
        assert page.locator(".p-messages").inner_text().strip()
        page.goto(f"{e2e_base_url}/portal/suppliers/?q={stamp}", wait_until="networkidle")
        page.locator("li.s-srow", has_text=page_name).locator("a.s-link").tap()
        page.wait_for_url(re.compile(r"/portal/suppliers/\d+/$"))
        page.wait_for_load_state("networkidle")
        assert page.locator("#id_name").input_value() == page_name
        assert page.locator("#id_phone").input_value().startswith("+39")
        # owner: deactivate and reactivate
        _tap(page, "button.s-danger")
        expect(page.locator(".p-edithead .p-pill.off")).to_be_visible()
        assert page.locator("button.s-danger").count() == 0
        page.locator("form[action$='/active/'] button.btn-primary").tap()
        expect(page.locator(".p-edithead .p-pill.off")).to_have_count(0)
        assert not _only_real_errors(errors), errors
    finally:
        retire_suppliers(name, page_name)


# ---- E5 staff sees no money -------------------------------------------------------------------


def test_e5_staff_sees_own_purchase_rates_but_stock_pages_show_no_euro(
    new_page, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    stamp = stock_data["stamp"]
    rosa_v = stock_data["rosa_variant"]
    email = f"e2e-stock-{uuid.uuid4().hex[:8]}@example.it"
    password = f"E2e-Staff-{uuid.uuid4().hex[:10]}-1x"
    seed_staff(email, password)
    try:
        page = new_page(360)
        errors = _watch_console(page)
        _login_as_owner(page, e2e_base_url, email, password)
        assert "/accounts/login" not in page.url, f"staff login failed: {page.url}"

        # stock list and card: no euro sign, no stock value, no cost lots
        page.goto(f"{e2e_base_url}/portal/stock/?q={stamp}", wait_until="networkidle")
        assert page.locator("li.s-row", has_text=f"{stamp} Rosa").count() == 1
        assert "€" not in page.locator("main, .s-page").first.inner_text()
        assert page.locator(".s-summary, .s-value").count() == 0

        # staff books a purchase: the detail page shows own rates and total
        page.goto(f"{e2e_base_url}/portal/purchases/new/", wait_until="networkidle")
        assert page.locator("[data-grand-total]").count() == 0  # live totals are owner-only
        _pick(page, f"{stamp} Ros", f"{stamp} Rosa")
        line = page.locator("#pl-lines [data-line]").first
        line.locator("[data-qty]").fill("3")
        line.locator("[data-rate]").fill("10")
        _tap(page, "button.s-save")
        page.wait_for_url(re.compile(r"/portal/purchases/\d+/$"))
        page.wait_for_load_state("networkidle")
        detail = page.locator(".s-page").inner_text()
        assert re.search(r"30[.,]00", detail), detail  # own purchase inside 24 h: rates shown
        assert page.locator("a[href$='/edit/']").count() == 1  # staff may edit within the window

        page.goto(f"{e2e_base_url}/portal/stock/v/{rosa_v}/", wait_until="networkidle")
        card = page.locator(".s-page").inner_text()
        assert "€" not in card, card
        assert page.locator(".s-owner-value").count() == 0
        assert _number(page.locator(".s-tile-main .s-tile-n").inner_text()) == 3
        page.goto(f"{e2e_base_url}/portal/stock/v/{rosa_v}/movements/", wait_until="networkidle")
        assert "€" not in page.locator(".s-page").inner_text()
        assert not _only_real_errors(errors), errors
    finally:
        retire_staff(email)
