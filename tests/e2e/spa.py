"""Waiting for a page change in the portal (D0011).

Portal links and forms change the page without a browser reload (htmx boost), so
`page.expect_navigation()` and `page.wait_for_load_state()` no longer tell when the next page is
there. `page_change` waits for either: the swapped-in page (static/shared/nav.js counts finished
page changes in html[data-nav-seq]) or a normal page load (another shell, a download page …).

`page.wait_for_url()` is not enough either: htmx changes the address as it swaps, before the new
page is settled. A `page_change` that follows one first waits for that change to finish, so its
late `nav:done` is not taken for the next one.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from playwright.sync_api import Page

_IDLE = """() => !document.documentElement.classList.contains("nav-busy")
    && !document.documentElement.dataset.navPending"""
_MARK = """() => {
    window.__navMark = (window.__navMark || 0) + 1;
    return [window.__navMark, document.documentElement.dataset.navSeq || "0"];
}"""
_CHANGED = """([mark, seq]) => window.__navMark !== mark
    || (document.documentElement.dataset.navSeq || "0") !== seq"""


@contextmanager
def page_change(page: Page, timeout: float = 30000) -> Iterator[None]:
    """`with page_change(page): page.click(...)` returns once the next page is in place."""
    page.wait_for_function(_IDLE, timeout=timeout)  # the last page change is over
    before = page.evaluate(_MARK)
    yield
    page.wait_for_function(_CHANGED, arg=before, timeout=timeout)
    page.wait_for_load_state("load")
