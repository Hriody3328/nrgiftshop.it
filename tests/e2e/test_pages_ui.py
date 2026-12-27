"""Content pages in a real browser (plan-009 slice B, §7 "UI checks" 1-8).

1. Sidebar -> Pages without a reload (D0011).
2-6. Shipping: suggested text, toolbar, link popover, live field, Word paste, picture,
     leave-without-saving question, Save draft, Publish, the storefront in IT and EN.
7. A custom page in the footer: publish, open, delete.
8. FAQ: two questions, reorder, publish.

The seed and the clean-up are in `page_seed.py`. The portal is English. Run with `-m mobile`
against the e2e server; the tests of this module run in file order.
"""

import re
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from page_seed import cleanup_pages, reset_pages
from PIL import Image
from playwright.sync_api import Browser, BrowserContext, Page, expect
from spa import page_change
from test_coupon_portal_ui import _login, _no_real_errors, _open, _problems
from test_mobile_layout import CHECK_JS, WIDTHS, _watch_console, limits
from test_spa_nav import click_menu, mark, same_document, settled
from test_storefront_ui import dismiss_cookie_bar, shot

pytestmark = pytest.mark.mobile

HEIGHT = 800
STAMP = secrets.token_hex(3)
SLOW = 10000
WORD = Path(__file__).resolve().parent / "fixtures" / "word.html"
CSP_JS = """() => {
    window.__csp = [];
    document.addEventListener('securitypolicyviolation',
        e => window.__csp.push(e.violatedDirective + ' ' + e.sourceFile + ':' + e.lineNumber));
}"""
# put `html` in the editor and select from [selector, offset] to [selector, offset] of its text
SELECT_JS = """(el, [html, from, to]) => {
    el.innerHTML = html;
    el.focus();
    const text = s => el.querySelector(s).firstChild;
    getSelection().setBaseAndExtent(text(from[0]), from[1], text(to[0]), to[1]);
}"""

PASTE_JS = """(el, html) => {
    const data = new DataTransfer();
    data.setData('text/html', html);
    data.setData('text/plain', 'plain fallback');
    el.dispatchEvent(new ClipboardEvent('paste',
        { clipboardData: data, bubbles: true, cancelable: true }));
}"""
DECODED_JS = "el => el.decode().then(() => el.naturalWidth > 0, () => false)"


@pytest.fixture(scope="module")
def numbers() -> Iterator[dict[str, int]]:
    """The number the next Shipping / FAQ version gets."""
    found = reset_pages()
    try:
        yield found
    finally:
        assert cleanup_pages() == 0


@pytest.fixture(scope="module")
def image_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("page") / "shop.jpg"
    Image.new("RGB", (1200, 800), (120, 40, 50)).save(path, "JPEG", quality=85)
    return path


@pytest.fixture
def new_context(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int = 390) -> BrowserContext:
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


def _click(page: Page, loc: Any) -> None:
    """A boosted click or submit (no "networkidle": the preview is a srcdoc iframe)."""
    with page_change(page):
        loc.click()
    assert "/accounts/" not in page.url, page.url


def _owner(new_context, base: str, credentials, path: str) -> tuple[Page, list[str]]:
    page, errors = _login(new_context, base, *credentials)
    page.set_viewport_size({"width": 1280, "height": HEIGHT})
    _open(page, base, path)
    mark(page)
    return page, errors


def _clean_console(errors: list[str]) -> None:
    _no_real_errors(errors)
    assert not [e for e in errors if "Content Security Policy" in e], errors


def _sweep(page: Page, label: str) -> None:
    found = []
    for width in WIDTHS:
        found += [f"{width}px: {p}" for p in _problems(page, width)]
    page.set_viewport_size({"width": 1280, "height": HEIGHT})
    assert not found, f"{label}:\n  " + "\n  ".join(found)


def _pill(page: Page) -> Any:
    return page.locator(".p-edithead .p-pill").first


def _open_row(page: Page, label: str) -> None:
    row = page.locator("a.pg-link").filter(
        has=page.locator(".s-name", has_text=re.compile(f"^{re.escape(label)}$"))
    )
    _click(page, row)
    expect(page.locator("#pg-form")).to_be_visible()


def _end_of(area: Any) -> None:
    """Caret at the end of the text, on a new line."""
    area.click()
    area.press("Control+End")
    area.press("Enter")


def _publish(page: Page, number: int) -> None:
    _click(page, page.get_by_role("button", name="Publish…"))
    assert "/publish/" in page.url, page.url
    _click(page, page.get_by_role("button", name="Publish", exact=True))
    expect(page.get_by_text(f"Version {number} is live.")).to_be_visible()
    expect(_pill(page)).to_have_text(f"Live v{number}")


def _storefront(new_context, width: int = 390) -> Page:
    page = new_context(width).new_page()
    page.errors = _watch_console(page)  # type: ignore[attr-defined]
    return page


def _visit(page: Page, url: str) -> None:
    response = page.goto(url, wait_until="networkidle")
    assert response is not None and response.status == 200, (url, response and response.status)
    dismiss_cookie_bar(page)


def _sweep_storefront(page: Page, shots: Path, name: str) -> None:
    found = []
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": HEIGHT})
        page.wait_for_timeout(200)
        problems = page.evaluate(CHECK_JS, limits(width, portal=False))
        if problems:
            shot(page, shots, f"{name}_{width}")
        found += [f"{width}px: {p}" for p in problems]
    found += page.errors  # type: ignore[attr-defined]
    assert not found, f"{name}:\n  " + "\n  ".join(found)


def _info_links(page: Page, title: str, *, heading: str) -> Any:
    column = page.locator("footer details.fg").filter(
        has=page.locator("h5", has_text=re.compile(f"^{heading}$"))
    )
    return column.locator("a", has_text=title)


# --- 1-6: the list, the Shipping editor, publish, storefront -----
def test_shipping_editor_publish_and_storefront(
    new_context,
    e2e_base_url: str,
    owner_credentials,
    numbers,
    image_file: Path,
    screenshot_dir: Path,
) -> None:
    base = e2e_base_url
    page, errors = _owner(new_context, base, owner_credentials, "/portal/")
    click_menu(page, "/portal/pages/")
    page.wait_for_url("**/portal/pages/")
    settled(page)
    assert same_document(page), "the Pages list reloaded the page"
    expect(page.locator("h1.p-h1")).to_contain_text("Pages")
    expect(page.locator(".pg-table").first.locator(".pg-row")).to_have_count(8)
    _sweep(page, "list")

    _open_row(page, "Shipping")
    assert same_document(page), "the editor reloaded the page"
    _click(page, page.get_by_role("button", name="Load suggested text"))
    expect(page.locator("#id_title_it")).to_have_value("Spedizioni")

    rte = page.locator("[data-pg-rte]").filter(has=page.locator("#id_body_it"))
    area = rte.locator(".pg-editable")
    source = page.locator("#id_body_it")
    preview = page.frame_locator("iframe.pg-frame").locator("#main")
    expect(area).to_contain_text("Spedizione gratuita")
    expect(preview).to_contain_text("Spedizione gratuita", timeout=SLOW)

    _end_of(area)
    area.press_sequentially("Titolo e2e")
    rte.locator("[data-pg-block]").select_option("h2")
    expect(source).to_have_value(re.compile("<h2>Titolo e2e</h2>"))

    area.press("End")
    area.press("Enter")
    area.press_sequentially("grassetto e2e normale")
    area.press("Home")
    for _ in "grassetto e2e":
        area.press("Shift+ArrowRight")
    bold = rte.locator("[data-pg-cmd=bold]")
    bold.click()
    expect(bold).to_have_attribute("aria-pressed", "true")
    expect(source).to_have_value(re.compile("<strong>grassetto e2e</strong> normale"))
    area.press("End")  # in the plain text again

    area.press("Enter")
    rte.locator("[data-pg-cmd=insertUnorderedList]").click()
    area.press_sequentially("punto e2e")
    expect(source).to_have_value(re.compile(r"<ul>\s*<li>punto e2e</li>\s*</ul>"))
    area.press("Enter")
    area.press("Enter")  # an empty item ends the list

    rte.locator("[data-pg-cmd=link]").click()
    dialog = page.locator("[data-pg-linkdlg]")
    expect(dialog).to_be_visible()
    dialog.locator("#pg-link-page").select_option(label="Contact")
    expect(dialog.locator("#pg-link-url")).to_have_value("/it/contatti/")
    dialog.locator("[data-pg-link=apply]").click()
    expect(dialog).to_be_hidden()
    expect(source).to_have_value(re.compile('<a href="/it/contatti/">Contact</a>'))

    value = (
        page.locator(".pg-tokens dt", has_text="[free_shipping_threshold]")
        .locator("xpath=following-sibling::dd[1]")
        .text_content()
        or ""
    ).strip()
    assert value and value != "(not set)", "the e2e shop has no free shipping threshold"
    area.press("Enter")
    area.press_sequentially("Soglia e2e: ")
    rte.locator("[data-pg-cmd=token]").click()
    page.locator("[data-pg-tokendlg] [data-pg-token=free_shipping_threshold]").click()
    expect(source).to_have_value(re.compile(r"Soglia e2e:.\[free_shipping_threshold\]"))
    expect(preview).to_contain_text(re.compile(rf"Soglia e2e:\s{re.escape(value)}"), timeout=SLOW)

    # 360 px: the toolbar is one row that scrolls sideways
    page.set_viewport_size({"width": 360, "height": HEIGHT})
    bar = rte.locator(".pg-tb")
    tops = bar.evaluate(
        "el => Array.from(el.children).map(c => Math.round(c.getBoundingClientRect().top))"
    )
    assert max(tops) - min(tops) < 8, f"the toolbar wraps at 360 px: {tops}"
    assert bar.evaluate("el => el.scrollWidth > el.clientWidth"), "the toolbar does not scroll"
    page.set_viewport_size({"width": 1280, "height": HEIGHT})

    # 3: paste from Word
    _end_of(area)
    area.evaluate(PASTE_JS, WORD.read_text(encoding="utf-8"))
    expect(source).to_have_value(re.compile("Secondo punto Word"))
    pasted = source.input_value()
    assert "mso" not in pasted.lower() and "style" not in pasted.lower(), pasted
    for kept in ("Titolo da Word", "Grassetto Word", "corsivo Word", "Primo punto Word"):
        assert kept in pasted, (kept, pasted)
    assert "<li>Primo punto Word</li>" in pasted, pasted

    # 4: a picture
    area.press("Control+End")
    area.press("Enter")
    with page.expect_file_chooser() as chooser:
        rte.locator("[data-pg-cmd=image]").click()
    chooser.value.set_files(str(image_file))
    picture = page.locator("[data-pg-imgdlg]")
    expect(picture).to_be_visible(timeout=SLOW)
    picture.locator("#pg-img-alt").fill(f"Negozio e2e {STAMP}")
    picture.locator("[data-pg-img=apply]").click()
    stored = re.compile(r"^/media/pages/[0-9a-f]{32}\.webp$")
    in_editor = area.locator(f"img[alt='Negozio e2e {STAMP}']")
    expect(in_editor).to_have_attribute("src", stored)
    assert in_editor.evaluate(DECODED_JS), "the picture is broken in the editor"
    in_preview = preview.locator(f"img[alt='Negozio e2e {STAMP}']")
    expect(in_preview).to_have_attribute("src", stored, timeout=SLOW)
    assert in_preview.evaluate(DECODED_JS), "the picture is broken in the preview"
    page.screenshot(path=str(screenshot_dir / "page_editor.png"))
    _sweep(page, "editor")

    # 5: leaving with unsaved changes asks first
    asked: list[str] = []

    def _stay(dialog: Any) -> None:
        asked.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", _stay)
    url = page.url
    click_menu(page, "/portal/banners/")
    page.wait_for_timeout(500)
    assert asked and "Leave without saving" in asked[0], asked
    assert page.url == url, page.url
    expect(area).to_contain_text("Titolo da Word")

    # 6: save, publish
    number = numbers["shipping"]
    _click(page, page.get_by_role("button", name="Save draft"))
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    expect(_pill(page)).to_have_text("Draft" if number == 1 else f"Live v{number - 1}")
    _publish(page, number)
    assert same_document(page), "saving and publishing reloaded the page"
    _clean_console(errors)

    shop = _storefront(new_context)
    _visit(shop, f"{base}/it/spedizioni/")
    main = shop.locator("main")
    expect(main.locator("h1")).to_have_text("Spedizioni")
    expect(main.locator("h2", has_text="Titolo e2e")).to_have_count(1)
    expect(main.locator("strong", has_text="grassetto e2e")).to_have_count(1)
    expect(main.locator("li", has_text="punto e2e")).to_have_count(1)
    expect(main.locator(".pg-body a[href='/it/contatti/']", has_text="Contact")).to_have_count(1)
    expect(main).to_contain_text(f"Soglia e2e: {value}")
    live_picture = main.locator(f"img[alt='Negozio e2e {STAMP}']")
    live_picture.scroll_into_view_if_needed()
    assert live_picture.evaluate(DECODED_JS), "the picture is broken on the storefront"
    expect(_info_links(shop, "Spedizioni", heading="Informazioni")).to_have_count(1)
    expect(shop.locator("head link[hreflang=en]")).to_have_attribute(
        "href", re.compile("/en/shipping/$")
    )
    _sweep_storefront(shop, screenshot_dir, "page_shipping_it")

    # the language switch goes to the translated address
    shop.set_viewport_size({"width": 1280, "height": HEIGHT})
    with shop.expect_navigation():
        shop.locator("header .lang button[value=en]").click()
    assert shop.url == f"{base}/en/shipping/", shop.url
    expect(shop.locator("main h1")).to_have_text("Shipping")
    expect(shop.locator("main h2", has_text="Pickup in our shop")).to_have_count(1)
    expect(_info_links(shop, "Shipping", heading="Information")).to_have_count(1)
    expect(shop.locator("head link[hreflang=it]")).to_have_attribute(
        "href", re.compile("/it/spedizioni/$")
    )
    _sweep_storefront(shop, screenshot_dir, "page_shipping_en")


# --- 8: FAQ -----
def test_faq_add_reorder_and_publish(
    new_context, e2e_base_url: str, owner_credentials, numbers, screenshot_dir: Path
) -> None:
    base = e2e_base_url
    page, errors = _owner(new_context, base, owner_credentials, "/portal/pages/")
    _open_row(page, "FAQ")
    page.fill("#id_title_it", "Domande frequenti")
    cards = page.locator(".pg-faq-item")
    expect(cards).to_have_count(1)
    first, second = f"Prima domanda {STAMP}", f"Seconda domanda {STAMP}"
    for i, question in enumerate((first, second)):
        if i:
            page.locator("[data-pg-faq-act=add]").click()
        expect(cards).to_have_count(i + 1)
        panel = cards.nth(i).locator("[data-pg-panel=it]")
        panel.locator("input[name=faq_q_it]").fill(question)
        answer = panel.locator(".pg-editable")
        answer.click()
        answer.press_sequentially(f"Risposta a {question}")
        expect(panel.locator("textarea[name=faq_a_it]")).to_have_value(re.compile(question))
    cards.nth(1).locator("[data-pg-faq-act=up]").click()
    expect(cards.nth(0).locator("input[name=faq_q_it]")).to_have_value(second)
    _sweep(page, "FAQ editor")
    _publish(page, numbers["faq"])
    _clean_console(errors)

    shop = _storefront(new_context)
    _visit(shop, f"{base}/en/faq/")
    items = shop.locator("details.faq-item")
    expect(items).to_have_count(2)
    expect(items.locator(".faq-q")).to_have_text([second, first])
    expect(items.nth(0).locator(".faq-q")).to_have_attribute("lang", "it")
    expect(items.nth(0).locator(".faq-a")).to_have_attribute("lang", "it")
    items.nth(0).locator("summary").click()
    expect(items.nth(0).locator(".faq-a")).to_contain_text(f"Risposta a {second}")
    _sweep_storefront(shop, screenshot_dir, "page_faq_en")


# --- 7: a custom page -----
def test_custom_page_in_footer_then_deleted(
    new_context, e2e_base_url: str, owner_credentials, numbers, screenshot_dir: Path
) -> None:
    base = e2e_base_url
    title, slug = f"ZZ e2e News {STAMP}", f"zz-e2e-news-{STAMP}"
    page, errors = _owner(new_context, base, owner_credentials, "/portal/pages/")
    _click(page, page.locator(".p-head a", has_text="New page"))
    assert same_document(page), "the new page form reloaded the page"
    page.fill("#id_title_it", title)
    page.fill("#id_slug", slug)
    page.locator("#id_in_footer").check()
    area = page.locator("[data-pg-rte]").filter(has=page.locator("#id_body_it"))
    area.locator(".pg-editable").click()
    area.locator(".pg-editable").press_sequentially(f"Novità {STAMP}")
    expect(page.locator("#id_body_it")).to_have_value(re.compile(STAMP))
    _sweep(page, "new page")
    _publish(page, 1)
    editor_path = re.sub(r"(publish/)?$", "", page.url.removeprefix(base))
    assert re.fullmatch(r"/portal/pages/\d+/", editor_path), page.url

    shop = _storefront(new_context)
    address = f"{base}/it/pagine/{slug}/"
    _visit(shop, address)
    expect(shop.locator("main h1")).to_have_text(title)
    expect(shop.locator("main")).to_contain_text(f"Novità {STAMP}")
    expect(_info_links(shop, title, heading="Informazioni")).to_have_attribute(
        "href", f"/it/pagine/{slug}/"
    )
    _sweep_storefront(shop, screenshot_dir, "page_custom_it")

    _click(page, page.locator(".pg-more a", has_text="Delete"))
    assert "/delete/" in page.url, page.url
    _click(page, page.get_by_role("button", name="Delete"))
    assert page.url.rstrip("/").endswith("/portal/pages"), page.url
    assert same_document(page), "deleting reloaded the page"
    expect(page.locator(".pg-row", has_text=title)).to_have_count(0)
    _clean_console(errors)

    assert shop.request.get(address).status == 404
    _visit(shop, f"{base}/it/")
    expect(shop.locator("footer a", has_text=title)).to_have_count(0)


# --- the toolbar at a caret -----
def test_bold_then_italic_at_the_caret_keeps_both(
    new_context, e2e_base_url: str, owner_credentials
) -> None:
    page, _ = _owner(new_context, e2e_base_url, owner_credentials, "/portal/pages/new/")
    rte = page.locator("[data-pg-rte]").filter(has=page.locator("#id_body_it"))
    rte.locator(".pg-editable").click()
    rte.locator("[data-pg-cmd=bold]").click()
    rte.locator("[data-pg-cmd=italic]").click()
    rte.locator(".pg-editable").press_sequentially("insieme")
    expect(page.locator("#id_body_it")).to_have_value(re.compile("<strong><em>insieme"))


# --- links in the text, leaving with changes, a refused publish -----
def test_links_stay_and_leaving_asks_only_on_the_editor(
    new_context, e2e_base_url: str, owner_credentials, numbers
) -> None:
    base = e2e_base_url
    title, slug = f"ZZ e2e Guard {STAMP}", f"zz-e2e-guard-{STAMP}"
    page, errors = _owner(new_context, base, owner_credentials, "/portal/pages/new/")
    page.evaluate(CSP_JS)
    page.fill("#id_title_it", title)
    page.fill("#id_slug", slug)
    rte = page.locator("[data-pg-rte]").filter(has=page.locator("#id_body_it"))
    area = rte.locator(".pg-editable")
    area.click()
    area.press_sequentially("Vai qui: ")
    rte.locator("[data-pg-cmd=link]").click()
    page.locator("#pg-link-url").fill("/it/contatti/")
    page.locator("[data-pg-link=apply]").click()
    expect(page.locator("#id_body_it")).to_have_value(re.compile('<a href="/it/contatti/">'))
    _click(page, page.get_by_role("button", name="Save draft"))
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    editor = page.url
    assert re.search(r"/portal/pages/\d+/$", editor), editor

    # a direct load: the link in the text is edited, not followed
    _open(page, base, editor.removeprefix(base))
    mark(page)
    area.locator("a").click()
    page.wait_for_timeout(700)
    assert page.url == editor and same_document(page), page.url
    expect(area.locator("a")).to_have_count(1)

    # Back with unsaved text asks first
    _open(page, base, "/portal/pages/")
    mark(page)
    listing = page.url
    _open_row(page, title)
    area.click()
    area.press("Control+End")
    area.press_sequentially(" non salvato")
    asked: list[str] = []
    stay = [True]

    def _answer(dialog: Any) -> None:
        asked.append(dialog.message)
        if stay[0]:
            dialog.dismiss()
        else:
            dialog.accept()

    page.on("dialog", _answer)
    page.go_back()
    expect(page).to_have_url(editor)
    page.wait_for_timeout(500)
    assert len(asked) == 1 and "Leave without saving" in asked[0], asked
    expect(area).to_contain_text("non salvato")
    assert same_document(page)
    assert not page.evaluate("document.documentElement.classList.contains('nav-busy')")
    stay[0] = False
    page.go_back()
    expect(page).to_have_url(listing)
    expect(page.locator(".pg-table").first).to_be_visible()
    assert len(asked) == 2, asked

    # a refused publish, then a good one: the confirm page never asks
    stay[0] = True
    asked.clear()
    settled(page)
    _open_row(page, title)
    _click(page, page.get_by_role("button", name="Publish…"))
    page.fill("#id_effective_from", "2099-01-01T10:00")
    _click(page, page.get_by_role("button", name="Publish", exact=True))
    expect(page.locator(".p-alert")).to_be_visible()
    page.fill("#id_effective_from", "")
    _click(page, page.get_by_role("button", name="Publish", exact=True))
    expect(page.get_by_text("Version 1 is live.")).to_be_visible()
    assert not asked, asked
    assert same_document(page)
    assert page.evaluate("window.__csp || []") == []
    _no_real_errors(errors)


# --- the toolbar on a wide screen, Back from the publish page -----
TOOLBAR_FITS = "el => el.scrollWidth <= el.clientWidth + 1"


def test_wide_toolbar_wraps_and_back_from_publish_returns_to_the_list(
    new_context, e2e_base_url: str, owner_credentials
) -> None:
    base = e2e_base_url
    title, slug = f"ZZ e2e Back {STAMP}", f"zz-e2e-back-{STAMP}"
    page, errors = _owner(new_context, base, owner_credentials, "/portal/pages/new/")
    page.evaluate(CSP_JS)
    toolbar = (
        page.locator("[data-pg-rte]").filter(has=page.locator("#id_body_it")).locator(".pg-tb")
    )
    assert toolbar.evaluate(TOOLBAR_FITS), "every toolbar button is in view at 1280 px"
    page.fill("#id_title_it", title)
    page.fill("#id_slug", slug)
    _click(page, page.get_by_role("button", name="Save draft"))
    expect(page.get_by_text("Draft saved.")).to_be_visible()

    _open(page, base, "/portal/pages/")
    mark(page)
    _open_row(page, title)
    editor = page.url
    _click(page, page.get_by_role("button", name="Publish…"))
    assert "/publish/" in page.url, page.url
    _click(page, page.get_by_role("link", name="Back", exact=True))
    expect(page).to_have_url(editor)
    back = page.locator("a.p-back")
    expect(back).to_have_attribute("href", "/portal/pages/")
    _click(page, back)
    expect(page).to_have_url(f"{base}/portal/pages/")
    assert same_document(page)
    assert page.evaluate("window.__csp || []") == []
    _no_real_errors(errors)


# --- edits across blocks write no style -----
BLOCKS = (
    "<h2>Titolo</h2><p>uno due</p><ul><li>tre</li></ul><p>quattro</p>"
    "<blockquote><p>cinque</p></blockquote><h3>sei</h3>"
)
ACROSS = (["h2", 3], ["p", 2])  # from inside the heading to inside the paragraph


def test_edits_across_blocks_and_bold_in_headings_write_no_style(
    new_context, e2e_base_url: str, owner_credentials
) -> None:
    page, errors = _owner(new_context, e2e_base_url, owner_credentials, "/portal/pages/new/")
    page.evaluate(CSP_JS)
    rte = page.locator("[data-pg-rte]").filter(has=page.locator("#id_body_it"))
    area = rte.locator(".pg-editable")
    source = page.locator("#id_body_it")

    def check(label: str, start: list, end: list, act: Any, expected: str) -> None:
        area.evaluate(SELECT_JS, [BLOCKS, start, end])
        act()
        expect(source, label).to_have_value(re.compile(expected))
        assert not area.locator("span, [style]").count(), (label, area.inner_html())
        assert page.evaluate("window.__csp") == [], label

    def keys(*names: str) -> Any:
        return lambda: [area.press(name) for name in names]

    at_p = ["p", 0]
    end_h2 = ["h2", 6]
    joined = "<h2>Titolouno due</h2>\\s*<ul>"
    check("Backspace", at_p, at_p, keys("Backspace"), joined)
    check("word Backspace", at_p, at_p, keys("Control+Backspace"), "<h2>[^<]*uno due</h2>")
    check("Delete", end_h2, end_h2, keys("Delete"), joined)
    check("typing", *ACROSS, lambda: area.press_sequentially("X Y"), "<h2>TitX Yo due</h2>")
    check("Delete a selection", *ACROSS, keys("Delete"), "<h2>Tito due</h2>")
    check("cut", *ACROSS, keys("Control+x"), "<h2>Tito due</h2>")
    check("Enter", *ACROSS, keys("Enter"), "<h2>Tit</h2>")
    check(
        "paste",
        *ACROSS,
        lambda: area.evaluate(PASTE_JS, "<p>Z</p>"),
        "<h2>TitZo due</h2>",
    )
    after_list = ["p:nth-of-type(2)", 0]
    check("after a list", after_list, after_list, keys("Backspace"), "<li>trequattro</li>")
    into_quote = ["p:nth-of-type(2)", 7]
    check("into a quote", into_quote, into_quote, keys("Delete"), "<p>quattrocinque</p>")

    bold = rte.locator("[data-pg-cmd=bold]")
    for name, selection in (
        ("h2 selection", (["h2", 0], ["h2", 3])),
        ("h3 caret", (["h3", 1], ["h3", 1])),
        ("h2 to p", ACROSS),
    ):
        check(f"Bold button, {name}", *selection, bold.click, "<h2>Titolo</h2>")
        check(f"Ctrl+B, {name}", *selection, keys("Control+b"), "<h2>Titolo</h2>")

    # Bold in a paragraph still works
    check("Bold in a paragraph", ["p", 0], ["p", 3], bold.click, "<p><strong>uno</strong> due</p>")
    _clean_console(errors)
