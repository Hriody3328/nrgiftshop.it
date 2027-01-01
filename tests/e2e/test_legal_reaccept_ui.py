"""Checkout re-acceptance (plan-009 slice B, §7 "UI checks" 9): a new terms version is published
while a guest fills the checkout. Confirm shows the notice with the box unticked and places
nothing; ticking again places the order with the new code.

Same needs as `test_checkout_ui.py` (seeded catalogue and stock). Run with `-m mobile`.
"""

import re
import secrets
from pathlib import Path

import pytest
from page_seed import free_limits, order_codes, publish_terms
from playwright.sync_api import expect
from test_checkout_ui import PHONE, open_checkout, shopper  # noqa: F401  (fixture)
from test_storefront_ui import shot

pytestmark = pytest.mark.mobile

NOTICE = "Le condizioni di vendita o l'informativa sulla privacy sono cambiate."


def test_new_terms_version_mid_checkout(shopper, e2e_base_url: str, screenshot_dir: Path):  # noqa: F811
    stamp = secrets.token_hex(4)
    email = f"e2e-reaccept-{stamp}@example.it"
    free_limits()
    page = shopper(PHONE)
    page.route(
        re.compile(r"^https://([a-z0-9-]+\.)*paypal(objects)?\.com/"), lambda route: route.abort()
    )
    open_checkout(page, e2e_base_url)
    hidden = page.locator("#co-form input[name=terms_version]")
    old_code = hidden.input_value()
    page.fill("#id_email", email)
    page.fill("#id_name", "Mario Rossi")
    page.fill("#id_phone", "3331234567")
    page.fill("#id_street", "Via Roma 1")
    page.fill("#id_cap", "50100")
    page.wait_for_load_state("networkidle")
    page.fill("#id_city", "Firenze")
    page.fill("#id_province", "FI")
    box = page.locator("#id_accept_terms")
    box.check()

    version = publish_terms(stamp)
    assert version["code"] == f"terms-v{version['number']}" != old_code, (version, old_code)

    with page.expect_navigation() as answer:
        page.locator("#co-submit").click()
    response = answer.value
    assert response is not None and response.status == 409, response and response.status
    expect(page.locator(".cbanner.err", has_text=NOTICE)).to_be_visible()
    expect(box).not_to_be_checked()
    expect(hidden).to_have_value(version["code"])
    expect(page.locator("#id_email")).to_have_value(email)
    shot(page, screenshot_dir, "checkout-reaccept-360")
    assert order_codes(email)["count"] == 0
    # the 409 itself is what the browser logs; nothing else may be there
    other = [e for e in page.errors if "status of 409" not in e]
    assert not other, other

    box.check()
    with page.expect_navigation():
        page.locator("#co-submit").click()
    assert "/cassa/fatto/" in page.url, (
        f"{page.url} ({shot(page, screenshot_dir, 'checkout-reaccept-failed')})"
    )
    expect(page.locator("main h1")).to_contain_text("Ordine ricevuto")
    stored = order_codes(email)
    assert stored["count"] == 1 and stored["terms"] == version["code"], (stored, version)
    free_limits()
