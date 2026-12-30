"""Mobile layout checks (plan-001 M1 / T22) at 360, 390, 768 and 1280 px.

Per page and width: no horizontal scroll, tap targets >= 44 px, form fields >= 16 px
(no iOS zoom), no console errors. Screenshots go to .x/.tmp/e2e/.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page

pytestmark = pytest.mark.mobile

WIDTHS = [360, 390, 768, 1280]
PUBLIC_PAGES = [
    "/it/",
    "/en/",
    "/accounts/login/",
    "/it/accedi/",
    "/it/negozio/",
    "/it/negozio/?cat=box-regalo&sort=price",
    # no seeded product has options; the product with variants is checked in test_storefront_ui.py
    "/it/prodotto/anello-solitario/",
    "/en/product/anello-solitario/",
    "/it/chi-siamo/",
    "/it/contatti/",
    "/it/preferiti/",
    "/it/privacy/",
    "/it/condizioni-di-vendita/",
]
PORTAL_PAGE = "/portal/"
MIN_TAP = 44
MIN_FONT_PX = 16
# Portal on a desktop (>= 1024 px, mouse): compact controls on purpose (owner asked for smaller
# type). Phones and tablets keep the 44 px / 16 px rules; the storefront keeps them everywhere.
DESKTOP_MIN_TAP = 20
DESKTOP_MIN_FONT_PX = 10


# Storefront footer: compact link rows on purpose at every width (owner asked twice for a smaller
# footer, 2026-12-14). 24 px is the WCAG 2.5.8 minimum.
FOOTER_MIN_TAP = 24


def limits(width: int, *, portal: bool) -> dict[str, int]:
    if portal and width >= 1024:
        return {"minTap": DESKTOP_MIN_TAP, "minFont": DESKTOP_MIN_FONT_PX}
    return {"minTap": MIN_TAP, "minFont": MIN_FONT_PX, "footerMinTap": FOOTER_MIN_TAP}


HEIGHT = 800

# Returns a list of problem descriptions found in the current document.
CHECK_JS = """
async ({minTap, minFont, footerMinTap = minTap}) => {
  // Measure the settled page: an entrance animation (a toast starts at scale .98) would make a
  // 44 px button read 43 px. Endless ones (spinners) never finish, so only finite ones, 2 s max.
  const finite = document.getAnimations().filter((a) => {
    const timing = a.effect && a.effect.getComputedTiming();
    return timing && timing.iterations !== Infinity;
  });
  await Promise.race([
    Promise.all(finite.map((a) => a.finished.catch(() => null))),
    new Promise((done) => setTimeout(done, 2000)),
  ]);
  const problems = [];
  const describe = (el) => {
    const id = el.id ? '#' + el.id : '';
    const cls = typeof el.className === 'string' && el.className
      ? '.' + el.className.trim().split(/\\s+/).join('.') : '';
    const text = (el.innerText || el.value || el.getAttribute('aria-label') || '')
      .trim().slice(0, 30);
    return `${el.tagName.toLowerCase()}${id}${cls} "${text}"`;
  };
  const isVisible = (el) => {
    if (el.closest('[hidden], [inert], [aria-hidden="true"], template')) return false;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') return false;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return false;
    // Off-canvas (slide-in menu while closed) is not tappable.
    if (rect.right <= 0 || rect.left >= window.innerWidth) return false;
    return true;
  };
  const isInlineTextLink = (el) =>
    el.tagName === 'A' &&
    getComputedStyle(el).display === 'inline' &&
    !!el.closest('p, li, td, dd, label, small, figcaption');
  // A "stretched link" (its ::after covers the positioned card) is tapped through the whole card.
  const stretchedArea = (el) => {
    if (el.tagName !== 'A') return null;
    const after = getComputedStyle(el, '::after');
    if (after.content === 'none' || after.position !== 'absolute') return null;
    const box = el.parentElement && el.parentElement.closest('.pc, [data-stretch]');
    return box ? box.getBoundingClientRect() : null;
  };
  const isSkipLink = (el) =>
    el.tagName === 'A' && /skip/i.test(el.className + ' ' + (el.getAttribute('href') || ''));

  if (document.documentElement.scrollWidth > window.innerWidth) {
    problems.push(
      `horizontal scroll: scrollWidth ${document.documentElement.scrollWidth} > ` +
      `innerWidth ${window.innerWidth}`);
  }

  const clickable = document.querySelectorAll(
    'a[href], button, input:not([type="hidden"]), select, [role="button"]');
  for (const el of clickable) {
    if (!isVisible(el) || isInlineTextLink(el) || isSkipLink(el)) continue;
    let target = el;
    // Checkboxes / radios are tapped through their label.
    if (el.tagName === 'INPUT' && ['checkbox', 'radio'].includes(el.type)) {
      const forLabel = el.id && document.querySelector(`label[for="${el.id}"]`);
      target = el.closest('label') || forLabel || el;
    }
    const rect = stretchedArea(el) || target.getBoundingClientRect();
    const need = el.closest('footer.footer') ? footerMinTap : minTap;
    if (rect.width < need - 0.5 || rect.height < need - 0.5) {
      problems.push(
        `tap target ${Math.round(rect.width)}x${Math.round(rect.height)} px: ${describe(target)}`);
    }
  }

  const fields = document.querySelectorAll(
    'input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"])' +
    ':not([type="submit"]):not([type="button"]), select, textarea');
  for (const el of fields) {
    if (!isVisible(el)) continue;
    const size = parseFloat(getComputedStyle(el).fontSize);
    if (size < minFont) problems.push(`font-size ${size}px < ${minFont}px: ${describe(el)}`);
  }
  return problems;
}
"""


# How far the report viewer's document is wider than its frame (plan-025).
FRAME_OVERFLOW_JS = """() => {
  const doc = document.getElementById('r-frame').contentDocument.documentElement;
  return doc.scrollWidth - doc.clientWidth;
}"""


@pytest.fixture
def make_context(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int) -> BrowserContext:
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


def _watch_console(page: Page) -> list[str]:
    errors: list[str] = []
    page.on(
        "console",
        lambda msg: (
            errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None
        ),
    )
    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    return errors


def _login_as_owner(page: Page, base_url: str, email: str, password: str) -> None:
    page.goto(f"{base_url}/accounts/login/")
    page.fill("input[name='login']", email)
    page.fill("input[name='password']", password)
    with page.expect_navigation():
        page.locator("form button[type='submit']").first.click()


def _slug(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", path.strip("/")) or "root"


def _check_page(
    page: Page, base_url: str, path: str, width: int, shots: Path, *, portal: bool = False
) -> None:
    errors = _watch_console(page)
    page.goto(f"{base_url}{path}", wait_until="networkidle")
    page.screenshot(path=str(shots / f"{_slug(path)}-{width}.png"), full_page=True)
    problems = page.evaluate(CHECK_JS, limits(width, portal=portal))
    problems += errors
    assert not problems, f"{path} @ {width}px:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_page_layout(
    make_context, e2e_base_url: str, screenshot_dir: Path, path: str, width: int
) -> None:
    page = make_context(width).new_page()
    # the sign-in page is styled by portal.css, so it follows the portal rules
    _check_page(
        page, e2e_base_url, path, width, screenshot_dir, portal=path.startswith("/accounts/")
    )


@pytest.mark.parametrize("width", WIDTHS)
def test_portal_home_layout(
    make_context,
    e2e_base_url: str,
    owner_credentials: tuple[str, str],
    screenshot_dir: Path,
    width: int,
) -> None:
    page = make_context(width).new_page()
    _login_as_owner(page, e2e_base_url, *owner_credentials)
    assert page.url.rstrip("/").endswith(PORTAL_PAGE.rstrip("/")), (
        f"owner login did not land on {PORTAL_PAGE}: {page.url}"
    )
    _check_page(page, e2e_base_url, PORTAL_PAGE, width, screenshot_dir, portal=True)


# --- plan-008 Build A: portal operations pages (T62 part) ---------------------------------


@pytest.fixture(scope="module")
def ops_day() -> dict:
    from ops_seed import seed_day

    day = seed_day()
    day["return"] = _seed_return(day["counter"])
    return day


def _seed_return(order_number: str) -> str:
    """One approved return (plan-012) of the counter sale, for the return pages."""
    from test_stock_ui import _orm  # imported late: test_stock_ui imports this module

    return _orm(f"""
        from apps.orders.models import Order, OrderLine
        from apps.orders.services.returns import LineAsk, create_return
        order = Order.objects.get(number="{order_number}")
        line = OrderLine.objects.filter(order=order).order_by("id").first()
        ret, _ = create_return(
            actor=owner, entry_key=uuid4(), order_id=order.pk, lines=[LineAsk(line.pk, 1)],
            reason="other")
        print(json.dumps(ret.number))
    """)


def _ops_pages(day: dict, *, owner: bool) -> list[str]:
    n = day
    pages = [
        "/portal/",
        "/portal/orders/",
        "/portal/orders/?tab=confirmed",
        "/portal/deliveries/",
        "/portal/counter-sale/",
        "/portal/record-payment/",
        f"/portal/counter-sale/done/{n['counter']}/",
        f"/portal/counter-sale/paypal/{n['pp_held']}/",  # plan-024
        f"/portal/counter-sale/paypal/{n['pp_cancelled']}/",
        f"/portal/orders/{n['pp_held']}/",
        f"/portal/orders/{n['c_new']}/",
        f"/portal/orders/{n['express_conf']}/",
        f"/portal/orders/{n['standard_conf']}/",
        f"/portal/orders/{n['pickup_conf']}/",
        f"/portal/orders/{n['cancel_decline']}/",
        f"/portal/orders/{n['counter']}/",
        f"/portal/orders/{n['standard_conf']}/slip/",
        f"/portal/orders/{n['counter']}/receipt/",
        "/portal/customers/",
        f"/portal/customers/{n['customer_id']}/",
        "/portal/coupons/",  # plan-011
        "/portal/returns/",  # plan-012
        "/portal/returns/?status=all",
        "/portal/returns/new/",
        f"/portal/returns/new/?order={n['counter']}",
        f"/portal/returns/{n['return']}/",
        f"/portal/returns/{n['return']}/receive/",
    ]
    if owner:
        pages += [f"/portal/returns/{n['return']}/reject/"]
        pages += [  # plan-025: the report viewers of the owner
            "/portal/orders/tax-free/",
            f"/portal/suppliers/{n['supplier_id']}/ledger/",
        ]
        pages += ["/portal/offers/"]  # plan-010: owner only (staff get a 403, no menu item)
        pages += ["/portal/coupons/new/", "/portal/offers/new/"]  # password first, then the form
        pages += [
            f"/portal/orders/{n['cancelling']}/",
            f"/portal/orders/{n['switch_c']}/",
            f"/portal/orders/{n['switch_c']}/owner/switch-to-c/",  # password first, then the card
            f"/portal/customers/{n['customer_id']}/verified/revoke/",  # password first
            "/portal/activity-log/",
        ]
    return pages


def _walk_ops_pages(
    page: Page, base_url: str, pages: list[str], width: int, shots: Path, password: str | None
) -> list[str]:
    from ops_checks import sticky_problems

    problems: list[str] = []
    errors = _watch_console(page)
    for path in pages:
        errors.clear()
        page.goto(f"{base_url}{path}", wait_until="networkidle")
        if "/accounts/reauthenticate" in page.url and password:
            page.fill("input[name='password']", password)
            with page.expect_navigation():
                page.locator("form:has(input[name='password']) button[type='submit']").first.click()
            page.wait_for_load_state("networkidle")
        if page.url.rstrip("/").endswith("/accounts/login"):
            problems.append(f"{path}: redirected to the login page")
            continue
        frame_overflow = 0
        if page.locator("[data-report]").count():  # a report viewer: wait for its document
            page.wait_for_selector("[data-report][data-state=ready]", timeout=20000)
            frame_overflow = page.evaluate(FRAME_OVERFLOW_JS)
        page.screenshot(path=str(shots / f"p8-{_slug(path)}-{width}.png"), full_page=True)
        found = page.evaluate(CHECK_JS, limits(width, portal=True))
        found += errors
        if frame_overflow > 0:
            found.append(f"horizontal scroll inside the report frame: {frame_overflow} px")
        found += sticky_problems(page) if width < 1024 else []
        problems += [f"{path} @ {width}px: {p}" for p in found]
    return problems


@pytest.mark.parametrize("width", WIDTHS)
def test_portal_ops_layout_staff(
    make_context, e2e_base_url: str, screenshot_dir: Path, ops_day: dict, width: int
) -> None:
    from ops_seed import STAFF_EMAIL, STAFF_PASSWORD

    page = make_context(width).new_page()
    _login_as_owner(page, e2e_base_url, STAFF_EMAIL, STAFF_PASSWORD)
    assert "/accounts/login" not in page.url, f"staff login failed: {page.url}"
    problems = _walk_ops_pages(
        page, e2e_base_url, _ops_pages(ops_day, owner=False), width, screenshot_dir, None
    )
    assert not problems, "\n  ".join(problems)


@pytest.mark.parametrize("width", WIDTHS)
def test_portal_ops_layout_owner(
    make_context,
    e2e_base_url: str,
    owner_credentials: tuple[str, str],
    screenshot_dir: Path,
    ops_day: dict,
    width: int,
) -> None:
    page = make_context(width).new_page()
    _login_as_owner(page, e2e_base_url, *owner_credentials)
    assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"
    problems = _walk_ops_pages(
        page,
        e2e_base_url,
        _ops_pages(ops_day, owner=True),
        width,
        screenshot_dir,
        owner_credentials[1],
    )
    assert not problems, "\n  ".join(problems)
