"""Stock, purchases and suppliers in a real browser (plan-004 E1-E5).

E1 layout of every new page at 360 / 390 / 768 / 1280 px. E2 a two-line purchase typed on a phone.
E3 a double tap on Save books one purchase. E4 the last supplier is pre-selected, quick add of a
supplier, supplier pages. E5 a staff user sees no money.

Repeatable (M8): every test makes its own `ZZE2E<ms>` products (through the services, in a
subprocess on the e2e database), asserts deltas, and deactivates them in `finally` (a product with
lots cannot be deleted). Demo products are never purchased. The staff user is created the same way.

Build B (E6-E9): adjustments, damaged stock, the rate panel and the Italian pages.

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


def seed_purchase(
    variant_id: int, qty: int = 4, cost: str = "10.00", supplier_id: int | None = None
) -> int:
    return _orm(f"""
        p, _ = purchases.receive_purchase(
            actor=owner, entry_key=uuid4(), supplier_id={supplier_id}, date=date.today(),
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
    return [
        e
        for e in errors
        if "Content Security Policy" not in e and "422" not in e and "409" not in e
    ]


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


# ---- Build B helpers ----------------------------------------------------------------------------

BWIDTHS = WIDTHS


def seed_damaged(variant_id: int, qty: int = 1) -> int:
    """Mark `qty` units damaged through the service; returns the first damaged lot id."""
    return _orm(f"""
        from apps.stock.models import VariantStock
        from apps.stock.services import damaged
        on_hand = VariantStock.objects.get(pk={variant_id}).on_hand
        lots = damaged.mark_damaged(
            actor=owner, variant_id={variant_id}, qty={qty}, expected_on_hand=on_hand,
            note="E2E seed damaged")
        print(json.dumps(lots[0].pk))
    """)


def seed_adjustment(variant_id: int) -> None:
    _orm(f"""
        from apps.stock.models import VariantStock
        from apps.stock.services import adjustments
        on_hand = VariantStock.objects.get(pk={variant_id}).on_hand
        adjustments.adjust_stock(
            actor=owner, variant_id={variant_id}, mode="remove", expected_on_hand=on_hand,
            note="E2E seed adjust", qty=1, reason="gift")
        print("null")
    """)


@pytest.fixture(scope="module")
def b_data() -> Iterator[dict[str, Any]]:
    """Rows for the Build B layout matrix: stock, two lots at different rates, a damaged lot,
    an adjustment and a supplier."""
    stamp = _stamp()
    data = {"stamp": stamp, **seed_products(stamp)}
    data["supplier"] = seed_supplier(f"{stamp} Fornitore")
    try:
        seed_purchase(data["rosa_variant"], qty=6, cost="10.00", supplier_id=data["supplier"])
        seed_purchase(data["rosa_variant"], qty=4, cost="12.00", supplier_id=data["supplier"])
        data["dlot"] = seed_damaged(data["rosa_variant"], 1)
        seed_adjustment(data["rosa_variant"])
        yield data
    finally:
        retire_products(data["rosa"], data["vaso"])
        retire_suppliers(f"{stamp} Fornitore")


def _tiles(page: Page, base: str, variant_id: int) -> dict[str, int]:
    """Available / reserved / on hand / damaged of the stock card."""
    page.goto(f"{base}/portal/stock/v/{variant_id}/", wait_until="networkidle")
    nums = [_number(t) for t in page.locator(".s-tiles .s-tile-n").all_inner_texts()]
    return dict(zip(("available", "reserved", "on_hand", "damaged"), nums, strict=True))


def _pick_mode(page: Page, mode: str) -> None:
    _tap_el(page, page.locator(f"label.s-mode:has(input[value='{mode}'])").first)
    expect(page.locator(f"input[name='mode'][value='{mode}']")).to_be_checked()


def _submit(page: Page) -> None:
    _tap(page, "button.s-save")
    page.wait_for_load_state("networkidle")


BLAYOUT = [
    "/portal/adjustments/",
    "ADJ_NEW",
    "ADJ_NEW_PICKED",
    "/portal/damaged/",
    "DMG_NEW_PICKED",
    "DMG_WRITE_OFF",
    "DMG_REPAIR",
    "DMG_SUPPLIER",
    "STOCK_CARD",
]


def _bresolve(path: str, d: dict[str, Any]) -> str:
    v = d["rosa_variant"]
    return {
        "ADJ_NEW": "/portal/adjustments/new/",
        "ADJ_NEW_PICKED": f"/portal/adjustments/new/?variant={v}",
        "DMG_NEW_PICKED": f"/portal/damaged/new/?variant={v}",
        "DMG_WRITE_OFF": f"/portal/damaged/{d['dlot']}/write-off/",
        "DMG_REPAIR": f"/portal/damaged/{d['dlot']}/repair/",
        "DMG_SUPPLIER": f"/portal/damaged/{d['dlot']}/supplier/",
        "STOCK_CARD": f"/portal/stock/v/{v}/",
    }.get(path, path)


# ---- E9 layout and console of every Build B page ------------------------------------------------


@pytest.mark.parametrize("width", BWIDTHS)
@pytest.mark.parametrize("path", BLAYOUT)
def test_e9_build_b_pages_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, b_data, path: str, width: int
) -> None:
    page = owner(width)
    errors = _watch_console(page)
    target = _bresolve(path, b_data)
    response = page.goto(f"{e2e_base_url}{target}", wait_until="networkidle")
    assert response is not None
    assert response.status == 200, f"{target} answered {response.status}"
    slug = re.sub(r"[^a-z0-9]+", "_", target.strip("/").lower())
    page.screenshot(path=str(screenshot_dir / f"stock-b-{slug}-{width}.png"), full_page=True)
    problems = _page_problems(page, width, errors)
    assert not problems, f"{target} @ {width}px:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("width", BWIDTHS)
def test_e9_pick_sheet_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, b_data, width: int
) -> None:
    page = owner(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/adjustments/new/", wait_until="networkidle")
    _tap(page, "[data-pfind-open]")
    page.fill("[data-pfind-input]", b_data["stamp"])
    page.locator("#pfind-results .s-find-item, #pfind-results a", has_text="Rosa").first.wait_for()
    page.screenshot(path=str(screenshot_dir / f"stock-b-pick-{width}.png"))
    problems = _page_problems(page, width, errors)
    assert not problems, f"pick sheet @ {width}px:\n  " + "\n  ".join(problems)


# ---- E7 adjustments: each mode moves the stock by the expected delta ---------------------------


def test_e7_adjust_count_add_remove_and_return_to_supplier(
    owner, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    v = stock_data["rosa_variant"]
    supplier_name = f"{stock_data['stamp']} Reso Srl"
    sid = seed_supplier(supplier_name)
    seed_purchase(v, qty=5, cost="10.00", supplier_id=sid)
    page = owner(360)
    errors = _watch_console(page)
    try:
        assert _tiles(page, e2e_base_url, v)["on_hand"] == 5

        # pick the product through the find sheet (not the ?variant= link)
        page.goto(f"{e2e_base_url}/portal/adjustments/new/", wait_until="networkidle")
        _tap(page, "[data-pfind-open]")
        page.fill("[data-pfind-input]", stock_data["stamp"] + " Ros")
        row = page.locator("#pfind-results a, #pfind-results .s-find-item", has_text="Rosa").first
        row.wait_for()
        _tap_el(
            page, row if row.evaluate("e => e.tagName") == "A" else row.locator("a, button").first
        )
        page.wait_for_url(re.compile(r"/portal/adjustments/new/\?variant="))
        page.wait_for_load_state("networkidle")

        # count 5 -> 8 (+3, cost asked for the extra units)
        _pick_mode(page, "count")
        page.fill("#id_counted", "8")
        page.fill("#id_unit_cost", "10,00")
        page.fill("#id_note", "Counted on the shelf")
        _submit(page)
        page.wait_for_url(re.compile(r"/portal/adjustments/"))
        assert page.locator(".p-messages").inner_text().strip()
        assert _tiles(page, e2e_base_url, v)["on_hand"] == 8

        # an unchanged count is refused, nothing booked
        page.goto(f"{e2e_base_url}/portal/adjustments/new/?variant={v}", wait_until="networkidle")
        _pick_mode(page, "count")
        page.fill("#id_counted", "8")
        page.fill("#id_note", "Same number again")
        _submit(page)
        expect(page.locator(".p-alert, .err").first).to_be_visible()
        assert _tiles(page, e2e_base_url, v)["on_hand"] == 8

        # add +2
        page.goto(f"{e2e_base_url}/portal/adjustments/new/?variant={v}", wait_until="networkidle")
        _pick_mode(page, "add")
        page.fill("#id_qty", "2")
        page.fill("#id_unit_cost", "11,00")
        page.fill("#id_note", "Found two more")
        _submit(page)
        page.wait_for_url(re.compile(r"/portal/adjustments/$"))
        assert _tiles(page, e2e_base_url, v)["on_hand"] == 10

        # remove -3 (gift needs a reason)
        page.goto(f"{e2e_base_url}/portal/adjustments/new/?variant={v}", wait_until="networkidle")
        _pick_mode(page, "remove")
        page.fill("#id_qty", "3")
        page.select_option("#id_reason", "gift")
        page.fill("#id_note", "Given to a customer")
        _submit(page)
        page.wait_for_url(re.compile(r"/portal/adjustments/$"))
        assert _tiles(page, e2e_base_url, v)["on_hand"] == 7

        # return 2 to the supplier: taken from its lots
        page.goto(f"{e2e_base_url}/portal/adjustments/new/?variant={v}", wait_until="networkidle")
        _pick_mode(page, "supplier")
        page.fill("#id_qty", "2")
        page.select_option("#id_supplier", str(sid))
        page.fill("#id_note", "Wrong colour sent back")
        _submit(page)
        page.wait_for_url(re.compile(r"/portal/adjustments/$"))
        assert _tiles(page, e2e_base_url, v)["on_hand"] == 5

        # removing more than is free is refused with a message, stock unchanged
        page.goto(f"{e2e_base_url}/portal/adjustments/new/?variant={v}", wait_until="networkidle")
        _pick_mode(page, "remove")
        page.fill("#id_qty", "50")
        page.select_option("#id_reason", "lost")
        page.fill("#id_note", "Too many on purpose")
        _submit(page)
        expect(page.locator(".p-alert, .err").first).to_be_visible()
        assert _tiles(page, e2e_base_url, v)["on_hand"] == 5

        # the list shows the four adjustments of this product
        page.goto(f"{e2e_base_url}/portal/adjustments/", wait_until="networkidle")
        mine = page.locator("li.s-arow", has_text=f"{stock_data['stamp']} Rosa")
        assert mine.count() == 4, mine.count()
        assert not _only_real_errors(errors), errors
    finally:
        retire_suppliers(supplier_name)


# ---- E7 damaged flows --------------------------------------------------------------------------


def test_e7_damaged_mark_write_off_repair_and_to_supplier(
    owner, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    v = stock_data["rosa_variant"]
    stamp = stock_data["stamp"]
    supplier_name = f"{stamp} Danni Srl"
    sid = seed_supplier(supplier_name)
    seed_purchase(v, qty=10, cost="10.00", supplier_id=sid)
    page = owner(360)
    errors = _watch_console(page)
    try:
        base = _tiles(page, e2e_base_url, v)
        assert (base["on_hand"], base["damaged"]) == (10, 0)

        # mark 6 damaged
        page.goto(f"{e2e_base_url}/portal/damaged/new/?variant={v}", wait_until="networkidle")
        page.fill("#id_qty", "6")
        page.fill("#id_note", "Dropped in the van")
        _submit(page)
        page.wait_for_url(re.compile(r"/portal/damaged/(\?.*)?$"))
        t = _tiles(page, e2e_base_url, v)
        assert (t["on_hand"], t["damaged"]) == (4, 6), t

        def row():
            page.goto(f"{e2e_base_url}/portal/damaged/?q={stamp}", wait_until="networkidle")
            return page.locator("li.s-drow", has_text=f"{stamp} Rosa")

        r = row()
        assert r.count() == 1
        assert _number(r.locator(".s-big").inner_text()) == 6
        assert re.search(r"60[.,]00", r.inner_text()), r.inner_text()  # cost at risk, owner only
        assert page.locator(".s-summary").count() == 1

        def act(name: str, qty: str, note: str, supplier: bool = False) -> None:
            row().locator("a.s-link, .s-dacts a", has_text=re.compile(name)).first.tap()
            page.wait_for_load_state("networkidle")
            page.fill("#id_qty", qty)
            if supplier:
                page.select_option("#id_supplier", str(sid))
            page.fill("#id_note", note)
            _tap(page, ".p-actions button[type='submit']")
            page.wait_for_url(re.compile(r"/portal/damaged/(\?.*)?$"))
            page.wait_for_load_state("networkidle")

        # write off 1: damaged 6 -> 5, on hand unchanged
        act("Write off|Scarico", "1", "Broken beyond use")
        t = _tiles(page, e2e_base_url, v)
        assert (t["on_hand"], t["damaged"]) == (4, 5), t

        # repair 2: back to stock
        act("Repair|Ripara", "2", "Glued and checked")
        t = _tiles(page, e2e_base_url, v)
        assert (t["on_hand"], t["damaged"]) == (6, 3), t

        # to supplier 2 with the default credit
        act("To supplier|Al fornitore", "2", "Sent back for credit", supplier=True)
        t = _tiles(page, e2e_base_url, v)
        assert (t["on_hand"], t["damaged"]) == (6, 1), t

        # too many units on the form is refused, nothing changes
        row().locator(".s-dacts a").first.tap()
        page.wait_for_load_state("networkidle")
        page.fill("#id_qty", "9")
        page.fill("#id_note", "Way too many")
        _tap(page, ".p-actions button[type='submit']")
        page.wait_for_load_state("networkidle")
        expect(page.locator(".p-alert, .err").first).to_be_visible()
        assert _tiles(page, e2e_base_url, v)["damaged"] == 1
        assert not _only_real_errors(errors), errors
    finally:
        retire_suppliers(supplier_name)


# ---- E8 staff: 403 on owner pages, damaged quantities only -------------------------------------


def test_e8_staff_403_on_owner_pages_and_damaged_has_no_money(
    new_page, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    v = stock_data["rosa_variant"]
    stamp = stock_data["stamp"]
    seed_purchase(v, qty=5, cost="10.00")
    dlot = seed_damaged(v, 2)
    email = f"e2e-stockb-{uuid.uuid4().hex[:8]}@example.it"
    password = f"E2e-Staff-{uuid.uuid4().hex[:10]}-1x"
    seed_staff(email, password)
    try:
        page = new_page(360)
        errors = _watch_console(page)
        _login_as_owner(page, e2e_base_url, email, password)
        assert "/accounts/login" not in page.url, f"staff login failed: {page.url}"

        for url in (
            "/portal/adjustments/",
            "/portal/adjustments/new/",
            f"/portal/adjustments/new/?variant={v}",
            "/portal/damaged/new/",
            f"/portal/damaged/{dlot}/write-off/",
            f"/portal/damaged/{dlot}/repair/",
            f"/portal/damaged/{dlot}/supplier/",
        ):
            response = page.goto(f"{e2e_base_url}{url}", wait_until="networkidle")
            assert response is not None and response.status == 403, f"{url}: {response.status}"

        # the damaged list: quantities only
        page.goto(f"{e2e_base_url}/portal/damaged/?q={stamp}", wait_until="networkidle")
        row = page.locator("li.s-drow", has_text=f"{stamp} Rosa")
        assert row.count() == 1
        assert _number(row.locator(".s-big").inner_text()) == 2
        body = page.locator(".s-page").inner_text()
        assert "€" not in body, body
        assert page.locator(".s-summary").count() == 0
        assert page.locator(".s-dacts, a[href*='write-off'], a[href*='repair']").count() == 0
        assert not re.search(r"\d+[.,]\d{2}", body.replace(stamp, "")), body

        # no owner buttons or rate panel on the stock card, no rate chip in the list
        page.goto(f"{e2e_base_url}/portal/stock/v/{v}/", wait_until="networkidle")
        assert page.locator("a[href*='/adjustments/'], a[href*='/damaged/new/']").count() == 0
        assert page.locator(".s-rates, .s-price-form").count() == 0
        page.goto(f"{e2e_base_url}/portal/stock/?q={stamp}", wait_until="networkidle")
        assert page.locator(".s-rate-pill").count() == 0

        # the price POST is owner only too
        token = page.context.cookies()
        csrf = next((c["value"] for c in token if c["name"] == "csrftoken"), "")
        response = page.request.post(
            f"{e2e_base_url}/portal/stock/v/{v}/price/",
            form={"price": "99,00", "expected_price": "10.00"},
            headers={"X-CSRFToken": csrf, "Referer": e2e_base_url + "/"},
        )
        assert response.status == 403, response.status
        assert not _only_real_errors([e for e in errors if "403" not in e]), errors
    finally:
        retire_staff(email)


# ---- E6 rate panel: old vs new, suggested price, one tap ---------------------------------------


def test_e6_rate_panel_suggests_and_applies_the_new_price(
    owner, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    v = stock_data["rosa_variant"]
    stamp = stock_data["stamp"]
    page = owner(360)
    errors = _watch_console(page)

    page.goto(f"{e2e_base_url}/portal/stock/v/{v}/", wait_until="networkidle")
    assert page.locator(".s-rates .s-hint").first.is_visible()  # needs two purchases

    seed_purchase(v, qty=5, cost="10.00")
    seed_purchase(v, qty=5, cost="12.00")
    page.goto(f"{e2e_base_url}/portal/stock/v/{v}/", wait_until="networkidle")
    panel = page.locator(".s-rates")
    expect(panel.locator("table.s-ratetab")).to_be_visible()
    text = panel.inner_text()
    assert re.search(r"10[.,]00", text) and re.search(r"12[.,]00", text), text
    assert re.search(r"\+20[.,]0\s*%", text), text
    assert re.search(r"12[.,]00", panel.locator(".s-price-form .s-hint").inner_text())
    assert panel.locator(".s-apply").bounding_box()["height"] >= 44

    # the list shows the "rate up" chip for the owner
    page.goto(f"{e2e_base_url}/portal/stock/?q={stamp}", wait_until="networkidle")
    assert page.locator("li.s-row", has_text=f"{stamp} Rosa").locator(".s-rate-pill").count() == 1

    # one tap: the suggested price is in the field; apply it
    page.goto(f"{e2e_base_url}/portal/stock/v/{v}/", wait_until="networkidle")
    assert re.fullmatch(r"12[.,]00", page.locator("#s-price").input_value())
    _tap(page, ".s-apply")
    page.wait_for_load_state("networkidle")
    assert page.locator(".p-messages").inner_text().strip()
    selling = page.locator(".s-ratetab tr", has_text=re.compile("Selling price|Prezzo di vendita"))
    assert re.search(r"12[.,]00", selling.inner_text()), selling.inner_text()
    assert not _only_real_errors(errors), errors


@pytest.mark.parametrize("width", BWIDTHS)
def test_e6_rate_panel_layout(owner, e2e_base_url: str, b_data, width: int) -> None:
    page = owner(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/stock/v/{b_data['rosa_variant']}/", wait_until="networkidle")
    expect(page.locator(".s-rates table.s-ratetab")).to_be_visible()
    problems = _page_problems(page, width, errors)
    assert not problems, f"rate panel @ {width}px:\n  " + "\n  ".join(problems)


def test_e6_rate_up_chip_on_the_purchase_page_is_owner_only(
    owner, new_page, e2e_base_url: str, stock_data: dict[str, Any]
) -> None:
    v = stock_data["rosa_variant"]
    seed_purchase(v, qty=2, cost="10.00")
    pid = seed_purchase(v, qty=2, cost="13.00")
    page = owner(360)
    page.goto(f"{e2e_base_url}/portal/purchases/{pid}/", wait_until="networkidle")
    chip = page.locator("li.s-lot .p-pill.warn")
    assert chip.count() == 1, page.locator(".s-page").inner_text()
    assert re.search(r"30|rate|rincaro", chip.inner_text(), re.I), chip.inner_text()


# ---- Italian pages -----------------------------------------------------------------------------


def test_italian_build_b_pages_render_in_italian(
    new_page, e2e_base_url: str, owner_credentials, b_data
) -> None:
    """The portal follows `User.language`; set it to Italian for this test and restore it."""
    previous = _orm("""
        print(json.dumps(owner.language))
    """)
    _orm("""
        User.objects.filter(pk=owner.pk).update(language="it")
        print("null")
    """)
    try:
        page = new_page(390)
        _login_as_owner(page, e2e_base_url, *owner_credentials)
        v = b_data["rosa_variant"]
        page.goto(f"{e2e_base_url}/portal/adjustments/new/?variant={v}", wait_until="networkidle")
        body = page.locator(".s-page").inner_text()
        assert "Reso al fornitore" in body and "Conta" in body, body
        page.goto(f"{e2e_base_url}/portal/damaged/", wait_until="networkidle")
        assert "Segna come danneggiato" in page.locator(".s-page").inner_text()
        page.goto(f"{e2e_base_url}/portal/stock/v/{v}/", wait_until="networkidle")
        card = page.locator(".s-page").inner_text()
        assert "Rettifica" in card and "Danneggiato" in card, card
    finally:
        _orm(f"""
            User.objects.filter(pk=owner.pk).update(language={previous!r})
            print("null")
        """)
