"""The charts of Home in a real browser: changing the period without a reload, the tooltip, the
figure buttons, and no sideways scroll at every width."""

import re

import pytest
from playwright.sync_api import Browser, expect
from test_stock_ui import _login

pytestmark = pytest.mark.mobile
SIZES = ((360, 800), (390, 844), (768, 1024), (1280, 800), (1920, 1080))


@pytest.fixture
def home(browser: Browser, e2e_base_url, owner_credentials):
    errors: list[str] = []
    context = browser.new_context(viewport={"width": 1366, "height": 900})
    page = context.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    _login(page, e2e_base_url, *owner_credentials)
    page.goto(f"{e2e_base_url}/portal/?range=90d", wait_until="networkidle")
    if not page.locator(".dx-plot").count():
        context.close()
        pytest.skip("no sale in the last 90 days in this database")
    yield page
    context.close()
    assert errors == []


def test_every_width(home):
    for width, height in SIZES:
        home.set_viewport_size({"width": width, "height": height})
        home.wait_for_timeout(200)
        assert home.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        svg = home.locator(".dx-plot svg").bounding_box()
        box = home.locator(".dx-plot").bounding_box()
        assert svg and box and abs(svg["width"] - box["width"]) <= 1, width


def test_figures_period_and_tooltip_without_a_reload(home):
    home.evaluate("window.__spa = 1")
    card = home.locator("[data-dx-card=trend]")
    card.locator("[data-dx-show=orders]").click()
    plot = home.locator(".dx-plot")
    plot.scroll_into_view_if_needed()
    plot.hover(position={"x": 200, "y": 80})
    plot.hover(position={"x": 210, "y": 80})
    expect(home.locator(".dx-tip.is-on")).to_contain_text("Orders")
    home.locator("#dx-p-7d").focus()
    home.keyboard.press("Enter")
    expect(home).to_have_url(re.compile(r"range=7d"))
    expect(home.locator("#dx-p-7d")).to_have_attribute("aria-current", "true")
    # the figure picked before stays picked, the keyboard focus stays on the link
    expect(card.locator("[data-dx-show=orders]")).to_have_attribute("aria-pressed", "true")
    expect(home.locator("#dx-p-7d")).to_be_focused()
    assert home.evaluate("window.__spa") == 1


def test_arrow_keys_read_the_chart(home):
    home.locator(".dx-plot").focus()
    home.keyboard.press("ArrowLeft")
    first = home.locator(".dx-tip.is-on").inner_text()
    home.keyboard.press("ArrowLeft")
    assert home.locator(".dx-tip.is-on").inner_text() != first
