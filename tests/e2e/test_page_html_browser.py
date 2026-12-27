"""The page sanitiser against a real browser parser (plan-009 F9d).

The output of `sanitize()` for every vector of the XSS corpus is put into a live Chromium document
(no CSP, so that anything executable would really run). The DOM may hold only the allowed elements
and attributes, no script-like URL, and nothing may run. Needs no server.
"""

import pytest
from playwright.sync_api import Page

from apps.content.page_html import MINI, sanitize
from apps.content.tests.test_page_html import IMAGES, IMG, WORD, XSS

pytestmark = pytest.mark.mobile

ALLOWED = {
    tag: [] for tag in ("p", "h2", "h3", "strong", "em", "ul", "ol", "li", "blockquote", "br")
}
ALLOWED["a"] = ["href", "rel"]
ALLOWED["img"] = ["src", "alt", "width", "height", "loading", "decoding"]

# alert() is what the corpus calls
TRAP = "window.alert = window.msgbox = () => { window.__pwned = 1; }; void 0;"

INSPECT_JS = """(allowed) => {
    const bad = [];
    document.querySelectorAll('.case').forEach((box) => {
        const walker = document.createTreeWalker(box, NodeFilter.SHOW_ALL);
        for (let n = walker.nextNode(); n; n = walker.nextNode()) {
            const where = `case ${box.dataset.n}: `;
            if (n.nodeType === Node.TEXT_NODE) continue;
            if (n.nodeType !== Node.ELEMENT_NODE) { bad.push(where + n.nodeName); continue; }
            if (n.namespaceURI !== 'http://www.w3.org/1999/xhtml'
                    || !Object.hasOwn(allowed, n.localName)) {
                bad.push(where + '<' + n.localName + '>');
                continue;
            }
            for (const a of n.attributes) {
                if (!allowed[n.localName].includes(a.name)) {
                    bad.push(where + n.localName + '[' + a.name + ']');
                } else if (a.name === 'href' || a.name === 'src') {
                    const url = new URL(a.value, 'https://shop.example.test/');
                    if (!['https:', 'mailto:', 'tel:'].includes(url.protocol)) {
                        bad.push(where + a.name + '=' + a.value);
                    }
                }
            }
        }
    });
    // nothing escaped its box into the rest of the document
    const outside = Array.from(document.body.children).filter((el) => !el.matches('.case'));
    outside.forEach((el) => bad.push('outside the boxes: <' + el.localName + '>'));
    return bad;
}"""


def _outputs() -> list[str]:
    corpus = [*XSS, WORD, f'<p><img src="{IMG}" alt=\'"><img src=x onerror=alert(1)>\'></p>']
    outputs = []
    for raw in corpus:
        outputs.append(sanitize(raw, images=IMAGES).html)
        outputs.append(sanitize(raw).html)  # render-time mode
        outputs.append(sanitize(raw, profile=MINI).html)
    return outputs


def _load(page: Page, parts: list[str]) -> None:
    boxes = "".join(f'<div class="case" data-n="{i}">{h}</div>' for i, h in enumerate(parts))
    page.set_content(f"<!doctype html><html><head></head><body>{boxes}</body></html>")
    page.wait_for_timeout(500)  # load / error / toggle handlers would have run by now


@pytest.fixture
def lab(page: Page) -> Page:
    page.route("**/*", lambda route: route.abort())  # nothing leaves the machine
    page.add_init_script(TRAP)
    page.goto("about:blank")
    page.evaluate(TRAP)
    return page


def test_the_harness_sees_a_script_run(lab: Page) -> None:
    """Control: unsanitised markup does run here, so a clean result means something."""
    _load(lab, ['<img src="https://x.invalid/x" onerror="window.__pwned = 1">'])
    assert lab.evaluate("window.__pwned") == 1
    assert lab.evaluate(INSPECT_JS, ALLOWED)


def test_sanitised_corpus_is_inert_in_chromium(lab: Page) -> None:
    assert len(XSS) >= 40
    dialogs: list[str] = []
    lab.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    _load(lab, _outputs())
    assert lab.locator(".case").count() == len(_outputs())
    bad = lab.evaluate(INSPECT_JS, ALLOWED)
    assert not bad, "\n".join(bad[:40])
    assert lab.evaluate("window.__pwned") is None and not dialogs, dialogs
