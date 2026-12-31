"""Coupons in the owner portal in a real browser (plan-011 C4, ui-verifier flows 4 and 5).

4. Owner: `/portal/coupons/` -> New (only the password opens in the dialog, then the form page)
   -> the preview updates (about 0.4 s after typing) -> Save with a password that ran out (the
   dialog asks for it, then the form is sent again by itself) -> the card shows "Uses 0 / 100";
   Pause, Resume (confirm page behind the password), Duplicate (the code is empty, status
   Paused), End now.
5. Staff: the list is visible, there are no action buttons, the detail is read-only and the write
   URLs answer 403.
Plus a layout sweep of the list, the form and the detail at 360 / 390 / 768 / 1280 px (no
horizontal scroll, taps >= 44 px, inputs >= 16 px on phones, no console errors).

The seed (staff user) is `ops_seed.seed_day()`. Needs the e2e server; Italian texts need the
plan-011 msgids merged (C5), so the portal is switched to English here.

    DJANGO_SETTINGS_MODULE=config.settings.e2e \\
      .venv/Scripts/python manage.py runserver 8001 --noreload     # e2e database
    E2E_BASE_URL=http://localhost:8001 E2E_OWNER_PASSWORD=... \\
      .venv/Scripts/python -m pytest tests/e2e/test_coupon_portal_ui.py -m mobile -q
"""

import re
import secrets
from collections.abc import Iterator
from typing import Any

import pytest
from offer_seed import age_session
from ops_seed import (
    STAFF_EMAIL,
    STAFF_PASSWORD,
    clear_rate_buckets,
    seed_day,
)
from playwright.sync_api import Browser, BrowserContext, Page, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _login_as_owner, _watch_console, limits

pytestmark = pytest.mark.mobile

PHONE = 360
HEIGHT = 800
TAIL = secrets.token_hex(3).upper()
CODE = f"E2E-{TAIL}"


@pytest.fixture(scope="module")
def seeded() -> dict[str, Any]:
    return seed_day()  # creates the staff user


@pytest.fixture(scope="module")
def english_owner() -> Iterator[None]:
    """The portal is English only for owner and staff, whatever `User.language` holds."""
    yield


@pytest.fixture
def new_context(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int = PHONE) -> BrowserContext:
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


def _login(new_context, base: str, email: str, password: str) -> tuple[Page, list[str]]:
    page = new_context().new_page()
    errors = _watch_console(page)
    _login_as_owner(page, base, email, password)
    if "/accounts/login" in page.url:  # a 429 from the login rate limit: clear and retry once
        clear_rate_buckets()
        _login_as_owner(page, base, email, password)
    assert "/accounts/login" not in page.url, f"login failed for {email}: {page.url}"
    return page, errors


def _open(page: Page, base: str, path: str) -> Any:
    response = page.goto(f"{base}{path}", wait_until="networkidle")
    assert response is not None
    return response


def _reauth_if_asked(page: Page, password: str) -> bool:
    page.wait_for_load_state("networkidle")
    if "/accounts/reauthenticate" not in page.url:
        return False
    page.fill("input[name='password']", password)
    with page_change(page):
        page.locator("form:has(input[name='password']) button[type='submit']").first.click()
    page.wait_for_load_state("networkidle")
    return True


def _go(page: Page, loc: Any, password: str = "") -> None:
    with page_change(page):
        loc.tap()
    page.wait_for_load_state("networkidle")
    if password:
        _reauth_if_asked(page, password)


def _no_real_errors(errors: list[str]) -> None:
    real = [
        e
        for e in errors
        if "Content Security Policy" not in e and "Failed to load resource" not in e
    ]
    assert not real, real


def _card(page: Page, code: str) -> Any:
    return page.locator(".cp-row", has_text=code)


def _age_password(page: Page) -> None:
    """Make the last password older than the 5 minutes it counts, so the gate is sure to ask."""
    keys = [k["value"] for k in page.context.cookies() if "session" in k["name"]]
    age_session(keys[0])


def _password_in_dialog(page: Page, password: str) -> None:
    expect(page.locator("#pe-modal[open] #pw-step-p")).to_be_visible(timeout=10000)
    # htmx takes the form over a moment after it is shown; a test types faster than that
    page.wait_for_function(
        "() => (document.querySelector('.pw-step')['htmx-internal-data'] || {}).listenerInfos"
    )
    page.fill("#pw-step-p", password)
    page.keyboard.press("Enter")


def _through_gate(page: Page, link: Any, password: str, path: str) -> None:
    """A link to New / Edit / Duplicate: only the password is in the dialog, then the form page."""
    _age_password(page)
    link.tap()
    _password_in_dialog(page, password)
    page.wait_for_url(re.compile(path))
    expect(page.locator("#coupon-form")).to_be_visible(timeout=10000)
    expect(page.locator("#pe-modal[open]")).to_have_count(0)


def _menu_action(page: Page, code: str, name: str, password: str = "") -> None:
    card = _card(page, code)
    card.locator(".cp-menu summary").tap()
    action = card.locator(".cp-menu-body").get_by_role(
        "button" if name in ("Pause", "End now") else "link", name=name
    )
    with page_change(page):
        action.tap()
    page.wait_for_load_state("networkidle")
    if password:
        _reauth_if_asked(page, password)


def _problems(page: Page, width: int) -> list[str]:
    page.set_viewport_size({"width": width, "height": HEIGHT})
    page.wait_for_timeout(200)
    return page.evaluate(CHECK_JS, limits(width, portal=True))


# --- Flow 4: the owner ---------------------------------------------------------
def test_flow4_owner_creates_pauses_resumes_duplicates_and_ends(
    new_context, e2e_base_url: str, owner_credentials, seeded, english_owner
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    page, errors = _login(new_context, base, email, password)

    _open(page, base, "/portal/coupons/")
    expect(page.locator("h1.p-h1")).to_contain_text("Coupons")
    new_link = page.get_by_role("link", name="New coupon").first
    expect(new_link).to_be_visible()
    _through_gate(page, new_link, password, r"/portal/coupons/new/$")

    # the form: Generate fills the code, typing updates the preview about 0.4 s later
    page.locator(".cp-gen").tap()
    expect(page.locator("#id_code")).to_have_value(re.compile(r"^[0-9A-Z]{8}$"), timeout=10000)
    page.fill("#id_code", CODE.lower())
    page.fill("#id_name", f"E2E coupon {TAIL}")
    page.fill("#id_text_it", "Dieci per cento")
    page.fill("#id_text_en", "Ten percent off")
    page.fill("#id_value", "10")
    page.fill("#id_max_uses", "100")
    preview = page.locator("#cp-preview")
    expect(preview.locator(".coupon-line--applied").first).to_be_visible(timeout=10000)
    expect(preview).to_contain_text("-€6.00")
    expect(preview).to_contain_text("Dieci per cento")
    expect(preview).to_contain_text("Ten percent off")
    page.fill("#cp-sample", "100")
    expect(preview).to_contain_text("-€10.00", timeout=10000)
    assert page.locator("#coupon-form [name=kind]:checked").get_attribute("value") == "percent"

    # Save after the password ran out: only the password opens in the dialog, the page and what
    # was typed stay behind it, and the form is then sent again by itself
    _age_password(page)
    page.locator("#coupon-form .p-savebar button[type=submit]").tap()
    _password_in_dialog(page, password)
    page.wait_for_url(re.compile(r"/portal/coupons/$"), timeout=15000)
    page.wait_for_load_state("networkidle")
    card = _card(page, CODE)
    expect(card).to_have_count(1)
    expect(card).to_contain_text("Uses 0 / 100")
    expect(card.locator(".p-pill").first).to_have_text("Active")

    # Pause (no password), Resume (confirm page behind the password), Duplicate, End now
    _menu_action(page, CODE, "Pause")
    expect(_card(page, CODE).locator(".p-pill").first).to_have_text("Paused")
    _menu_action(page, CODE, "Resume", password)
    assert "/resume/" in page.url, page.url
    expect(page.locator(".o-confirm-card")).to_contain_text(CODE)
    with page_change(page):
        page.get_by_role("button", name="Resume coupon").tap()
    page.wait_for_load_state("networkidle")
    expect(_card(page, CODE).locator(".p-pill").first).to_have_text("Active")

    _card(page, CODE).locator(".cp-menu summary").tap()
    duplicate = _card(page, CODE).locator(".cp-menu-body").get_by_role("link", name="Duplicate")
    _through_gate(page, duplicate, password, r"/portal/coupons/new/\?from=\d+$")
    assert page.locator("#id_code").input_value() == ""
    assert page.locator("#coupon-form [name=status]:checked").get_attribute("value") == "paused"
    assert page.locator("#id_name").input_value() == f"E2E coupon {TAIL}"
    with page_change(page):
        page.go_back()
    page.wait_for_load_state("networkidle")
    if "/portal/coupons/" not in page.url or "new" in page.url:
        _open(page, base, "/portal/coupons/")

    _menu_action(page, CODE, "End now")
    expect(_card(page, CODE).locator(".p-pill").first).to_have_text("Expired")

    # the detail page of the coupon is read-only for the owner too, with an Edit button
    _go(page, _card(page, CODE).locator(".cp-link"))
    expect(page.locator("h1.p-h1")).to_have_text(CODE)
    assert page.get_by_role("link", name="Edit").count() == 1
    _no_real_errors(errors)


# --- Flow 5: staff -------------------------------------------------------------
def test_flow5_staff_reads_but_cannot_write(
    new_context, e2e_base_url: str, seeded, english_owner
) -> None:
    base = e2e_base_url
    page, errors = _login(new_context, base, STAFF_EMAIL, STAFF_PASSWORD)
    _open(page, base, "/portal/coupons/")
    expect(page.locator("h1.p-h1")).to_contain_text("Coupons")
    assert page.get_by_role("link", name="New coupon").count() == 0
    assert page.locator(".cp-menu").count() == 0
    rows = page.locator(".cp-row")
    if rows.count():  # the coupon of flow 4, when it ran first
        _go(page, rows.first.locator(".cp-link"))
        expect(page.locator(".cp-detail")).to_be_visible()
        assert page.get_by_role("link", name="Edit").count() == 0
        details = " ".join(page.locator(".cp-dl").all_inner_texts())
        assert "@" not in details.replace("recipient", "")  # staff never see recipient emails
    for path in ("/portal/coupons/new/", "/portal/coupons/products/"):
        assert _open(page, base, path).status == 403, path
    _no_real_errors(errors)


# --- Layout sweep --------------------------------------------------------------
def test_layout_of_the_coupon_pages_at_all_widths(
    new_context, e2e_base_url: str, owner_credentials, seeded, english_owner
) -> None:
    base = e2e_base_url
    email, password = owner_credentials
    page, errors = _login(new_context, base, email, password)
    for path in ("/portal/coupons/", "/portal/coupons/new/"):
        _open(page, base, path)
        _reauth_if_asked(page, password)
        if "/accounts/reauthenticate" in page.url:
            _open(page, base, path)
        for width in WIDTHS:
            problems = _problems(page, width)
            assert not problems, f"{path} @ {width}px:\n  " + "\n  ".join(problems)
            horizontal = page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            assert not horizontal, f"{path} @ {width}px scrolls sideways"
    # the preview sits at the top on phones and in the right column from 1024 px
    _open(page, base, "/portal/coupons/new/")
    page.set_viewport_size({"width": PHONE, "height": HEIGHT})
    top = page.locator(".cp-side").bounding_box()
    form_top = page.locator("#coupon-form").bounding_box()
    assert top and form_top and top["y"] < form_top["y"]
    page.set_viewport_size({"width": 1280, "height": HEIGHT})
    side = page.locator(".cp-side").bounding_box()
    main = page.locator("#coupon-form").bounding_box()
    assert side and main and side["x"] > main["x"]
    _no_real_errors(errors)
    assert re.fullmatch(r"E2E-[0-9A-F]{6}", CODE)
