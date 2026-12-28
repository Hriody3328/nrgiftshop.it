"""plan-029 in a real browser, 360 / 390 / 768 / 1280 px: the stock ledger and the price changes,
opened from the menu in place (D0011), filtered, printed as a report; the editor's last-price line
and its dialog. The data comes from `ops_seed.seed_day` plus one price change from a purchase.

    E2E_BASE_URL=http://127.0.0.1:8001 .venv/Scripts/python -m pytest \\
      tests/e2e/test_stock_ledger_ui.py -m mobile -p no:randomly -q
"""

from pathlib import Path
from typing import Any

import pytest
from ops_seed import seed_day
from playwright.sync_api import Page, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, _watch_console, limits
from test_reports_ui import (
    MODAL_TOOLS,
    NO_PDF,
    _closes,
    _downloads,
    _go,
    _menu,
    _modal_ready,
    _open_modal,
    _tap,
)
from test_spa_nav import same_document
from test_stock_ui import _orm

pytestmark = pytest.mark.mobile

WIDTHS = [360, 390, 768, 1280]
LEDGER = "/portal/reports/stock-ledger/"
PRICES = "/portal/reports/price-changes/"


@pytest.fixture(scope="module")
def rosa() -> dict[str, Any]:
    """The day's Rosa: sold and held; bought here once more, with a new selling price, plus one
    movement of the damaged kind."""
    day = seed_day()
    return _orm(f"""
        import json, uuid
        from decimal import Decimal
        from django.utils import timezone
        from apps.accounts.models import User
        from apps.catalogue.models import Product
        from apps.catalogue.services.prices import PriceSource, set_variant_price
        from apps.stock.models import VariantStock
        from apps.stock.services.damaged import mark_damaged
        from apps.stock.services.purchases import LineInput, receive_purchase
        owner = User.objects.filter(role="owner", is_active=True).first()
        product = Product.objects.get(name_it="{day["rosa"]}")
        variant = product.variants.first()
        purchase, _ = receive_purchase(
            actor=owner, entry_key=uuid.uuid4(), supplier_id={day["supplier_id"]},
            date=timezone.localdate(), lines=[LineInput(variant.pk, 7, Decimal("4.00"))],
            bill_total=Decimal("28.00"),
        )
        source = PriceSource("purchase", purchase.pk, purchase.number)
        set_variant_price(variant, "33.00", "40.00", actor=owner, source=source)
        stock = VariantStock.objects.get(variant=variant)
        mark_damaged(actor=owner, variant_id=variant.pk, qty=1,
                     expected_on_hand=stock.on_hand, note="a scratch on the lid")
        stock.refresh_from_db()
        print(json.dumps({{
            "product": product.pk, "name": product.name_en or product.name_it,
            "purchase": purchase.number, "purchase_id": purchase.pk, "on_hand": stock.on_hand,
        }}))
    """)


def _layout(page: Page, width: int, shots: Path, name: str) -> None:
    page.screenshot(path=str(shots / f"plan029-{name}-{width}.png"), full_page=True)
    problems = page.evaluate(CHECK_JS, limits(width, portal=True))
    assert not problems, problems


def _pick_product(page: Page, box: str, name: str) -> None:
    field = page.locator(f"{box} .p-combo-input")
    field.click()
    field.fill(name)
    option = page.locator(f"{box} .p-combo-opt", has_text=name).first
    expect(option).to_be_visible()
    with page_change(page):  # choosing sends the form
        option.click()
    assert same_document(page)


@pytest.mark.parametrize("width", WIDTHS)
def test_stock_ledger(make_page, e2e_base_url, screenshot_dir, rosa, width: int) -> None:
    page = make_page(width, 800)
    errors = _watch_console(page)
    _menu(page, e2e_base_url, width, LEDGER)
    expect(page.locator(".rx-empty")).to_contain_text("Choose a product")
    _layout(page, width, screenshot_dir, "ledger-empty")

    _pick_product(page, ".rx-product", rosa["name"])
    closing = page.locator(".rx-kpi.is-main dd")
    expect(closing).to_have_text(str(rosa["on_hand"]))
    expect(page.locator(".rx-tb tbody tr").last.locator(".c-bal")).to_have_text(
        str(rosa["on_hand"])
    )
    _layout(page, width, screenshot_dir, "ledger")

    page.fill("#lg-number", rosa["purchase"])
    _go(page, ".rx-acts button[type=submit]")
    expect(page.locator(".rx-tb tbody tr")).to_have_count(1)
    expect(closing).to_have_text(str(rosa["on_hand"]))  # a filter never changes it
    expect(page.locator(".rx")).to_contain_text("Hidden rows also change the balance.")
    _layout(page, width, screenshot_dir, "ledger-filtered")

    _open_modal(page, ".rx-out a[data-report-modal]")
    _modal_ready(page, "Stock ledger", rosa["purchase"])
    page.screenshot(path=str(screenshot_dir / f"plan029-ledger-modal-{width}.png"))
    pdf = _downloads(page, e2e_base_url, rf"stock-ledger-{rosa['product']}-\d{{8}}", MODAL_TOOLS)
    _closes(page, "x")
    _go(page, f".rx-tb a[href='/portal/purchases/{rosa['purchase_id']}/']")
    assert not errors, errors
    if not pdf:
        pytest.skip(NO_PDF)


@pytest.mark.parametrize("width", WIDTHS)
def test_price_changes(make_page, e2e_base_url, screenshot_dir, rosa, width: int) -> None:
    page = make_page(width, 800)
    errors = _watch_console(page)
    _menu(page, e2e_base_url, width, PRICES)
    _layout(page, width, screenshot_dir, "prices")
    _pick_product(page, ".rx-product", rosa["name"])
    first = page.locator(".rx-tb tbody tr").first
    expect(first).to_contain_text("€33.00")
    expect(first).to_contain_text(rosa["purchase"])
    _layout(page, width, screenshot_dir, "prices-product")
    _open_modal(page, ".rx-out a[data-report-modal]")
    _modal_ready(page, "Price changes", rosa["purchase"])
    pdf = _downloads(page, e2e_base_url, rf"price-changes-{rosa['product']}-\d{{8}}", MODAL_TOOLS)
    _closes(page, "x")

    _go(page, f".rx-tb a[href='/portal/products/{rosa['product']}/']")
    line = page.locator(".pe-lastprice")
    expect(line).to_contain_text(rosa["purchase"])
    _tap(page, ".pe-lastprice a")
    dialog = page.locator("#pe-modal[open]")
    expect(dialog).to_contain_text("€33.00")
    assert same_document(page)
    page.wait_for_timeout(400)  # the open animation is over
    page.screenshot(path=str(screenshot_dir / f"plan029-dialog-{width}.png"))
    problems = page.evaluate(CHECK_JS, limits(width, portal=True))
    assert not problems, problems
    _tap(page, "#pe-modal .pe-dlg-foot [data-pe-close]")
    expect(page.locator("#pe-modal[open]")).to_have_count(0)
    page.goto(f"{e2e_base_url}/portal/products/{rosa['product']}/prices/")
    _layout(page, width, screenshot_dir, "prices-page")
    assert not errors, errors
    if not pdf:
        pytest.skip(NO_PDF)
