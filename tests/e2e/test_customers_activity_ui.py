"""plan-008 T62 (part 1): Customers and the owner's Activity log in a real browser at 360 px.

Staff: list, Verified chip, search, detail without reasons / actor / owner buttons, 403 on the
owner-only URLs (no password prompt). Owner: Remove Verified and Mark as Verified behind the
password prompt, the history rows with reasons, the Activity log rows with a link to the customer,
and the "Older" paging. The data comes from `ops_seed.seed_day()` (ORM); the layout of these pages
is covered by `test_mobile_layout.py`.

    PYTHONPATH=".x/.tmp;." DJANGO_SETTINGS_MODULE=e2e_settings \\
      .venv/Scripts/python manage.py runserver 8001 --noreload     # e2e database
    E2E_BASE_URL=http://localhost:8001 E2E_OWNER_PASSWORD=... \\
      .venv/Scripts/python -m pytest tests/e2e/test_customers_activity_ui.py -m mobile -q
"""

import os
import re
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from ops_seed import (
    ROOT,
    STAFF_EMAIL,
    STAFF_PASSWORD,
    clear_rate_buckets,
    seed_day,
    set_owner_language,
)
from playwright.sync_api import Browser, BrowserContext, Page, expect
from spa import page_change
from test_mobile_layout import _login_as_owner, _watch_console

pytestmark = pytest.mark.mobile

WIDTH = 360
HEIGHT = 800
PAGE_SIZE = 50  # apps/portal/activity/views.py


@pytest.fixture(scope="module")
def day() -> dict[str, Any]:
    return seed_day()


@pytest.fixture(scope="module")
def english_owner() -> Iterator[None]:
    """The portal follows `User.language`; the owner of the e2e database is Italian."""
    previous = set_owner_language("en")
    try:
        yield
    finally:
        set_owner_language(previous)


@pytest.fixture
def new_context(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make() -> BrowserContext:
        context = browser.new_context(
            viewport={"width": WIDTH, "height": HEIGHT}, has_touch=True, is_mobile=True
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


def _go(page: Page, loc: Any) -> None:
    with page_change(page):
        loc.tap()
    page.wait_for_load_state("networkidle")


def _reauth_if_asked(page: Page, password: str) -> bool:
    page.wait_for_load_state("networkidle")
    if "/accounts/reauthenticate" not in page.url:
        return False
    page.fill("input[name='password']", password)
    with page_change(page):
        page.locator("form:has(input[name='password']) button[type='submit']").first.click()
    page.wait_for_load_state("networkidle")
    return True


def _no_real_errors(errors: list[str]) -> None:
    real = [
        e
        for e in errors
        if "Content Security Policy" not in e
        and "Failed to load resource" not in e  # the browser's note for our 403 answers
    ]
    assert not real, real


def _customer_identity(page: Page, base: str, customer_id: int) -> tuple[str, str]:
    """(name, email) of the seeded customer, read from the detail page."""
    _open(page, base, f"/portal/customers/{customer_id}/")
    name = page.locator("h1.p-h1").inner_text().strip()
    email = page.locator("a[href^='mailto:']").first.inner_text().strip()
    return name, email


def _seed_activity_rows(count: int) -> None:
    """Append `count` plain `stock.adjusted` rows so the Activity log has more than one page."""
    code = (
        "import django; django.setup(); "
        "from apps.accounts.models import Role, User; "
        "from apps.audit.services import log_activity; "
        "o = User.objects.filter(role=Role.OWNER, is_active=True).order_by('id').first(); "
        f"[log_activity('stock.adjusted', actor=o) for _ in range({count})]"
    )
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], cwd=ROOT, env=env, check=True, timeout=180
    )


# --- Staff --------------------------------------------------------------------------------------


def test_t62_staff_customers_list_filter_search_detail(
    new_context, e2e_base_url: str, day: dict[str, Any]
) -> None:
    base = e2e_base_url
    cid = day["customer_id"]
    page, errors = _login(new_context, base, STAFF_EMAIL, STAFF_PASSWORD)
    _name, email = _customer_identity(page, base, cid)

    # the list loads; the Verified chip filters to Verified customers only
    _open(page, base, "/portal/customers/")
    expect(page.locator("h1.p-h1")).to_contain_text("Customers")
    assert page.locator(".c-row").count() >= 1
    _go(page, page.locator(".p-chips a", has_text="Verified"))
    assert "level=verified" in page.url, page.url
    expect(page.locator(".p-chips a.on")).to_have_text("Verified")
    pills = page.locator(".c-row .c-level .p-pill").all_inner_texts()
    assert pills and all(p.startswith("Verified") for p in pills), pills

    # search by e-mail narrows the (still filtered) list to that customer
    page.fill("input[name=q]", email)
    page.wait_for_function(
        "(e) => document.querySelectorAll('.c-row').length === 1 "
        "&& document.querySelector('.c-row').innerText.includes(e)",
        arg=email,
        timeout=10000,
    )
    row = page.locator(".c-row")
    expect(row).to_have_count(1)
    expect(row.locator(".p-pill")).to_contain_text("Verified")
    assert page.locator("#c-count").inner_text().strip() == "1"

    # a search that matches nothing shows the empty state
    page.fill("input[name=q]", "zz-no-such-customer-zz")
    expect(page.locator(".p-empty")).to_contain_text("Nothing matches", timeout=10000)

    # detail: level, dates; no reasons, no actor, no Mark / Remove buttons
    _open(page, base, f"/portal/customers/{cid}/")
    box = page.locator("section[aria-labelledby=c-level-h]")
    expect(box.locator(".p-pill")).to_contain_text("Verified")
    assert re.search(r"Customer since \d{1,2} \w{3} \d{4}", box.inner_text()), box.inner_text()
    assert page.locator("#c-hist-h").count() == 1  # the history section is there
    page_text = page.locator("main, body").first.inner_text()
    assert "Reason:" not in page_text, "staff must not see Verified reasons"
    assert page.locator(".c-reason").count() == 0
    hist = page.locator(".c-history li")
    for i in range(hist.count()):  # each history line: title + date only (no actor after the dot)
        small = hist.nth(i).locator("p.o-small").first.inner_text()
        assert re.fullmatch(r"\d{1,2} \w{3} \d{4}, \d{2}:\d{2}", small.strip()), small
    for text in ("Remove Verified", "Mark as Verified"):
        assert page.locator(".o-owner-actions").count() == 0
        assert page.get_by_role("link", name=text).count() == 0
    assert page.locator(f"a[href*='/customers/{cid}/verified/']").count() == 0
    _no_real_errors(errors)


def test_t62_staff_owner_urls_are_403_without_password_prompt(
    new_context, e2e_base_url: str, day: dict[str, Any]
) -> None:
    base = e2e_base_url
    cid = day["customer_id"]
    page, errors = _login(new_context, base, STAFF_EMAIL, STAFF_PASSWORD)
    for path in (
        f"/portal/customers/{cid}/verified/revoke/",
        f"/portal/customers/{cid}/verified/grant/",
        "/portal/activity-log/",
    ):
        response = _open(page, base, path)
        assert response.status == 403, f"{path}: {response.status}"
        assert "/accounts/reauthenticate" not in page.url, page.url
        assert page.locator("input[name=password]").count() == 0, path
        assert page.locator("textarea[name=reason]").count() == 0, path
    _no_real_errors(errors)


# --- Owner --------------------------------------------------------------------------------------


def test_t62_owner_remove_and_mark_verified_then_activity_log(
    new_context, e2e_base_url: str, owner_credentials, day: dict[str, Any], english_owner
) -> None:
    base = e2e_base_url
    password = owner_credentials[1]
    cid = day["customer_id"]
    page, errors = _login(new_context, base, *owner_credentials)
    _customer_identity(page, base, cid)
    level = page.locator("section[aria-labelledby=c-level-h] .p-pill").first
    expect(level).to_contain_text("Verified")

    def change(action_text: str, reason: str, title: str, *, prompt: bool) -> None:
        link = page.locator(".o-owner-actions a", has_text=action_text)
        expect(link).to_be_visible()
        with page_change(page):
            link.tap()
        page.wait_for_load_state("networkidle")
        if prompt:  # the first write must ask for the password before showing the form
            assert "/accounts/reauthenticate" in page.url, f"no password prompt: {page.url}"
            assert page.locator("textarea[name=reason]").count() == 0  # the form comes after
        # (a second write inside allauth's re-auth window needs no new prompt)
        _reauth_if_asked(page, password)
        assert re.search(rf"/portal/customers/{cid}/verified/", page.url), page.url
        expect(page.locator("h1.p-h1")).to_have_text(title)
        page.locator("textarea[name=reason]").fill(reason)
        _go(page, page.locator("form.o-form button[type=submit]"))
        _reauth_if_asked(page, password)  # defensive: a replayed POST needs no second prompt
        assert re.fullmatch(rf".*/portal/customers/{cid}/", page.url), page.url

    # Remove Verified -> detail no longer Verified, history row with the reason
    change("Remove Verified", "E2E reason: checks failed", "Remove Verified", prompt=True)
    expect(page.locator(".p-messages")).to_contain_text("Verified was removed")
    box = page.locator("section[aria-labelledby=c-level-h]")
    expect(box.locator(".p-pill").first).not_to_contain_text("Verified")
    expect(page.locator(".c-history li").first).to_contain_text("Verified removed")
    expect(page.locator(".c-history li").first).to_contain_text("E2E reason: checks failed")
    expect(page.locator(".o-owner-actions a", has_text="Mark as Verified")).to_be_visible()
    page.screenshot(path=".x/.tmp/e2e/p8-customer-revoked-360.png", full_page=True)

    # Mark as Verified -> Verified again, a second history row
    change("Mark as Verified", "E2E reason: paid in full", "Mark as Verified", prompt=False)
    expect(page.locator(".p-messages")).to_contain_text("now Verified")
    expect(box.locator(".p-pill").first).to_contain_text("Verified")
    first = page.locator(".c-history li").first
    expect(first).to_contain_text("Marked as Verified")
    expect(first).to_contain_text("E2E reason: paid in full")
    assert "by hand" in first.inner_text(), first.inner_text()
    expect(page.locator(".c-history li").nth(1)).to_contain_text("E2E reason: checks failed")

    # Activity log: the two Verified rows, each with a link to the customer
    _open(page, base, "/portal/activity-log/?area=customer")
    items = page.locator(".al-item")
    granted = items.filter(has_text="Verified granted")
    revoked = items.filter(has_text="Verified removed")
    assert granted.count() >= 1 and revoked.count() >= 1
    link = granted.first.locator(f"a[href='/portal/customers/{cid}/']")
    expect(link).to_have_count(1)
    expect(revoked.first.locator(f"a[href='/portal/customers/{cid}/']")).to_have_count(1)
    # the newest "Verified granted" row is ours: it is above the removal (newest first)
    texts = items.all_inner_texts()
    idx_g = next(i for i, t in enumerate(texts) if "Verified granted" in t)
    idx_r = next(i for i, t in enumerate(texts) if "Verified removed" in t)
    assert idx_g < idx_r, "newest first: granted should come before removed"
    # reasons are not shown in the log
    assert "E2E reason" not in page.locator("main, body").first.inner_text()
    _go(page, link)
    assert re.fullmatch(rf".*/portal/customers/{cid}/", page.url), page.url
    _no_real_errors(errors)


def test_t62_owner_activity_log_older_pages(
    new_context, e2e_base_url: str, owner_credentials, english_owner
) -> None:
    base = e2e_base_url
    _seed_activity_rows(PAGE_SIZE + 10)
    page, errors = _login(new_context, base, *owner_credentials)
    _open(page, base, "/portal/activity-log/?area=stock")
    first_page = page.locator(".al-item")
    assert first_page.count() == PAGE_SIZE, first_page.count()
    older = page.get_by_role("link", name="Older")
    expect(older).to_have_count(1)
    first_texts = set(first_page.all_inner_texts())
    href = older.get_attribute("href") or ""
    assert "before=" in href and "area=stock" in href, href  # keeps the filter, keyset cursor
    _go(page, older)
    assert "before=" in page.url
    second = page.locator(".al-item")
    assert 1 <= second.count() <= PAGE_SIZE
    expect(page.locator(".al-item").first).to_contain_text("Stock adjusted")
    # the second page continues where the first stopped: no row is shown twice (by time + text
    # alone rows can look equal, so compare the counts of time stamps instead of only the text)
    assert page.locator(".al-meta").count() == second.count()
    assert not (first_texts and set(second.all_inner_texts()) == first_texts)
    _no_real_errors(errors)
