# ruff: noqa: F811  (fixtures are imported from the returns and stock e2e files)
"""Needs review -> the password in the dialog -> the money page (owner 2027-01-01), at 360, 768 and
1280 px: the list opens only the password in the dialog, the page then loads once and normally, the
chips fill the boxes, Clear works, and both pages fit (no sideways scroll, tap targets, console).

    E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python -m pytest \\
      tests/e2e/test_money_page_ui.py -m mobile -q -p no:randomly
"""

import pytest
from offer_seed import age_session
from playwright.sync_api import Page, expect
from test_mobile_layout import _watch_console
from test_returns_ui import _check, sale  # noqa: F401
from test_stock_ui import (  # noqa: F401
    _login,
    _only_real_errors,
    _orm,
    _tap,
    clear_rate_buckets,
    new_page,
)

pytestmark = pytest.mark.mobile


def _flag(order_id: int) -> None:
    _orm(f"""
        from apps.orders.models import Order
        from apps.orders.services.review import flag_review
        flag_review(Order.objects.get(pk={order_id}), reason="store_paid_late")
        print("null")
    """)


def _age_password(page: Page) -> None:
    age_session(next(c["value"] for c in page.context.cookies() if "session" in c["name"]))


@pytest.mark.parametrize("width", [360, 768, 1280])
def test_from_the_review_list_to_a_cleared_order(
    new_page, e2e_base_url: str, owner_credentials, sale, width: int
) -> None:
    email, password = owner_credentials
    _flag(sale["order_id"])
    page = new_page(width)
    _login(page, e2e_base_url, email, password)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/portal/payments/review/", wait_until="networkidle")
    _check(page, width, errors, "review-list")

    # the password is too old: it is asked in the dialog, over the list
    _age_password(page)
    row = f".pm-rlink[href$='/{sale['order']}/']"
    _tap(page, row)
    field = page.locator("#pe-modal[open] #pw-step-p")
    expect(field).to_be_visible()
    assert page.url.endswith("/portal/payments/review/")
    page.wait_for_function(
        "() => (document.querySelector('.pw-step')['htmx-internal-data'] || {}).listenerInfos"
    )
    field.fill(password)
    page.keyboard.press("Enter")
    page.wait_for_url(f"**/portal/payments/orders/{sale['order']}/")
    page.wait_for_load_state("networkidle")
    assert page.locator("body").get_attribute("data-shell") == "portal-plain"
    _check(page, width, errors, "money-page")

    # a chip fills the amount; nothing is sent by it
    page.locator(".pm-more.is-danger summary").click()
    reverse = page.locator("form:has(input[value=reverse])")
    expect(reverse.locator("[name=amount]")).to_have_value("")
    reverse.locator("[data-pm-fld]:has([name=amount]) .pm-chip").click()
    expect(reverse.locator("[name=amount]")).to_have_value("30.00")
    reverse.locator(".pm-chip", has_text="Typed by mistake").click()
    expect(reverse.locator("[name=reason]")).to_have_value("Typed by mistake")
    _check(page, width, errors, "money-reverse")

    clear = page.locator("form:has(input[value=clear])")
    clear.locator(".pm-chip", has_text="Checked in PayPal").click()
    clear.locator("button[type=submit]").click()
    expect(page.locator(".p-toast-text").first).to_have_text("The review flag was cleared.")
    expect(page.locator("form:has(input[value=clear])")).to_have_count(0)

    # a fresh password: the next row opens at once, without the dialog
    _flag(sale["order_id"])
    page.goto(f"{e2e_base_url}/portal/payments/review/", wait_until="networkidle")
    _tap(page, row)
    page.wait_for_url(f"**/portal/payments/orders/{sale['order']}/")
    expect(page.locator(".pm-sum")).to_be_visible()
    assert not _only_real_errors(errors), errors
