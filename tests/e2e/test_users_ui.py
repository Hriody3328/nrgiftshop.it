"""Portal Users screens in a real browser (plan-017 E1 / E6 / E8): layout and the staff life cycle.

Layout: Users list, New staff, a user edit page, password reset and re-authentication pages at
360 / 390 / 768 / 1280 px. Flow: add a staff user, deactivate, reactivate, owner self-protection.
The staff user created by the flow test is left deactivated (users cannot be deleted).

Needs a running server with the e2e database and an owner (see conftest.py):

    E2E_BASE_URL=http://localhost:8001 uv run pytest tests/e2e/test_users_ui.py \\
      -m mobile --browser-channel chrome -q
"""

import re
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _login_as_owner, _watch_console, limits

pytestmark = pytest.mark.mobile

HEIGHT = 800
USERS = "/portal/users/"
LAYOUT_PAGES = [
    USERS,
    f"{USERS}new/",
    "FIRST_USER_EDIT",  # resolved at run time: the first card on the list
    "/accounts/password/reset/",
    "/accounts/reauthenticate/",
]
INVITE_MSG = r"invite link was emailed|link di invito"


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
    """A logged-in owner page at the given width (default 360 px)."""

    def _make(width: int = 360) -> Page:
        page = new_page(width)
        _login_as_owner(page, e2e_base_url, *owner_credentials)
        assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"
        return page

    return _make


def _reauth_if_asked(page: Page, password: str) -> None:
    """The first Users POST after login asks for the owner password; the POST is replayed."""
    page.wait_for_load_state("networkidle")
    if "/accounts/reauthenticate" in page.url:
        page.fill("input[name='password']", password)
        with page_change(page):
            page.locator("form:has(input[name='password']) button[type='submit']").first.click()
        page.wait_for_load_state("networkidle")


def _submit(page: Page, selector: str, password: str) -> None:
    """Tap a submit button, then handle the password prompt if it appears."""
    with page_change(page):
        if page.evaluate("'ontouchstart' in window"):
            page.locator(selector).first.tap()
        else:
            page.locator(selector).first.click()
    _reauth_if_asked(page, password)


def _without_hidden_file_inputs(page: Page, problems: list[str]) -> list[str]:
    """Drop problems of a file input hidden behind a tall visible <label> (not a tap target)."""
    kept = []
    for problem in problems:
        match = re.search(r"input#(\w+)", problem)
        if match:
            label = page.locator(f"label[for='{match.group(1)}']").first
            box = label.bounding_box() if label.count() and label.is_visible() else None
            if (
                page.locator(f"#{match.group(1)}").get_attribute("type") == "file"
                and box
                and box["height"] >= 44
            ):
                continue
        kept.append(problem)
    return kept


def _confirm_active_in_dialog(page: Page, password: str) -> None:
    """Tap Deactivate / Reactivate on a user page: the question opens in the dialog (owner
    2026-12-29). Confirm it; when the password is asked in the dialog, type it and confirm again.
    The answer moves to the user page without a reload."""
    user_url = page.url
    page.locator("a[href$='/active/']").first.tap()
    page.wait_for_selector("#pe-modal[open] .pe-dlg-foot button[type='submit']")
    assert page.url == user_url  # a dialog, not a page change
    for _ in range(2):
        page.locator("#pe-modal .pe-dlg-foot button[type='submit']").tap()
        page.wait_for_function(
            "() => !document.querySelector('#pe-modal[open]')"
            " || document.querySelector('#pe-modal[open] input[name=password]')"
        )
        if not page.locator("#pe-modal[open] input[name='password']").count():
            break
        page.fill("#pe-modal input[name='password']", password)
        page.locator("#pe-modal .pw-step button[type='submit']").tap()
        page.wait_for_selector("#pe-modal[open] .pe-dlg-foot button[type='submit']")
    page.wait_for_load_state("networkidle")


def _card(page: Page, email: str):
    return page.locator("li.p-usercard", has_text=email)


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("path", LAYOUT_PAGES)
def test_users_page_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, path: str, width: int
) -> None:
    page = owner(width)
    errors = _watch_console(page)
    if path == "FIRST_USER_EDIT":
        page.goto(f"{e2e_base_url}{USERS}", wait_until="networkidle")
        href = page.locator("li.p-usercard a.p-userlink").first.get_attribute("href")
        assert href, "no user card on the list"
        path = href
    page.goto(f"{e2e_base_url}{path}", wait_until="networkidle")
    slug = re.sub(r"[^a-z0-9]+", "_", path.strip("/").lower())
    page.screenshot(path=str(screenshot_dir / f"users-{slug}-{width}.png"), full_page=True)
    problems = _without_hidden_file_inputs(
        page, page.evaluate(CHECK_JS, limits(width, portal=True))
    )
    problems += errors
    assert not problems, f"{path} @ {width}px:\n  " + "\n  ".join(problems)


def test_staff_life_cycle_and_owner_protection(owner, e2e_base_url: str, owner_credentials) -> None:
    owner_email, password = owner_credentials
    email = f"e2e-staff-{uuid.uuid4().hex[:10]}@example.it"
    page = owner(360)

    # add staff: no password field; an invite link is emailed
    page.goto(f"{e2e_base_url}{USERS}new/", wait_until="networkidle")
    assert page.locator("input[type='password']").count() == 0
    page.fill("#id_full_name", "E2E Staff")
    page.fill("#id_email", email)
    _submit(page, "button.p-save", password)
    assert "/accounts/reauthenticate" not in page.url
    assert re.search(INVITE_MSG, page.locator(".p-messages").inner_text()), page.url
    edit_url = page.url
    assert re.search(r"/portal/users/\d+/$", edit_url), edit_url

    try:
        # the new card shows Staff / Active
        page.goto(f"{e2e_base_url}{USERS}?q={email}", wait_until="networkidle")  # the list pages
        card = _card(page, email)
        assert card.count() == 1
        assert "is-off" not in (card.get_attribute("class") or "")
        pills = card.locator(".p-pill")
        assert pills.count() == 2
        assert re.search(r"staff|personale", pills.nth(0).inner_text(), re.I)
        assert re.search(r"active|attiv", pills.nth(1).inner_text(), re.I)
        assert not re.search(r"inactive|inattiv|non attiv", pills.nth(1).inner_text(), re.I)

        # deactivate through the confirm page
        with page_change(page):
            card.locator("a.p-userlink").tap()
        page.wait_for_load_state("networkidle")
        _confirm_active_in_dialog(page, password)
        page.goto(f"{e2e_base_url}{USERS}?q={email}", wait_until="networkidle")  # the list pages
        card = _card(page, email)
        assert "is-off" in (card.get_attribute("class") or "")
        assert re.search(r"inactive|inattiv|non attiv", card.inner_text(), re.I)
        cards = page.locator("li.p-usercard")
        # listed last: inactive users sit together at the end, no active one comes after them
        flags = [
            "is-off" in (cards.nth(i).get_attribute("class") or "") for i in range(cards.count())
        ]
        assert flags == sorted(flags), flags

        # reactivate
        with page_change(page):
            card.locator("a.p-userlink").tap()
        page.wait_for_load_state("networkidle")
        _confirm_active_in_dialog(page, password)
        page.goto(f"{e2e_base_url}{USERS}?q={email}", wait_until="networkidle")  # the list pages
        card = _card(page, email)
        assert "is-off" not in (card.get_attribute("class") or "")
        assert not re.search(r"inactive|inattiv|non attiv", card.inner_text(), re.I)
    finally:
        # leave the staff user deactivated (users cannot be deleted)
        page.goto(f"{e2e_base_url}{edit_url.removeprefix(e2e_base_url)}", wait_until="networkidle")
        toggle = page.locator("a[href$='/active/']").first
        if toggle.count() and "is-danger" in (toggle.get_attribute("class") or ""):
            _confirm_active_in_dialog(page, password)
    page.goto(f"{e2e_base_url}{USERS}?q={email}", wait_until="networkidle")
    assert "is-off" in (_card(page, email).get_attribute("class") or "")

    # the owner's own page: no demote / deactivate buttons, a reason line instead
    page.goto(f"{e2e_base_url}{USERS}?q={owner_email}", wait_until="networkidle")
    with page_change(page):
        page.locator("li.p-usercard", has_text=owner_email).locator("a.p-userlink").tap()
    page.wait_for_load_state("networkidle")
    assert page.locator("a[href$='/active/']").count() == 0
    assert page.locator("a[href$='/role/']").count() == 0
    assert page.locator(".p-reason").inner_text().strip()


def test_staff_cannot_sign_in_with_a_password_and_anonymous_is_redirected(
    new_page, e2e_base_url: str, owner
) -> None:
    # the invited staff user has an unusable password: a guessed one is refused
    owner_page = owner(360)
    owner_page.goto(f"{e2e_base_url}{USERS}?q=e2e-staff-", wait_until="networkidle")
    staff = owner_page.locator("li.p-usercard .p-useremail", has_text="e2e-staff-")
    assert staff.count() >= 1, "run the life-cycle test first"
    staff_email = staff.first.inner_text().strip()

    anon = new_page(360)
    anon.goto(f"{e2e_base_url}/accounts/login/")
    anon.fill("input[name='login']", staff_email)
    anon.fill("input[name='password']", "Made-Up-Password-98765")
    with page_change(anon):
        anon.locator("form button[type='submit']").first.click()
    assert "/accounts/login" in anon.url, anon.url
    assert "/portal" not in anon.url

    # anonymous: the Users list sends to the login page
    anon.goto(f"{e2e_base_url}{USERS}", wait_until="networkidle")
    assert "/accounts/login" in anon.url, anon.url


def test_allauth_email_management_is_not_available(owner, e2e_base_url: str) -> None:
    page = owner(360)
    response = page.goto(f"{e2e_base_url}/accounts/email/")
    assert response is not None
    assert response.status == 404
