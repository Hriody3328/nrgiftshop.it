"""Numbered pager + rows-per-page data for the stock, purchases and suppliers lists."""

from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

from django.core.paginator import EmptyPage, Page, PageNotAnInteger, Paginator

from apps.accounts.models import User
from apps.portal import services as portal_services
from apps.portal.selectors import PER_PAGE_CHOICES


def numbered_pager(
    page: Page, link: Callable[[int | None], str], *, key: str, per_page: int, next_url: str
) -> dict[str, Any]:
    """Prev / next links and page numbers with "…" gaps. `link(n)` builds the URL of page n
    (None = the list without a page). `key` names the preference the rows-per-page menu sets."""

    def url(number: int) -> str:
        return link(number if number > 1 else None)

    numbers = page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
    return {
        "show": page.paginator.num_pages > 1,
        "prev": url(page.previous_page_number()) if page.has_previous() else "",
        "next": url(page.next_page_number()) if page.has_next() else "",
        "items": [
            {
                "number": n,
                "url": "" if n == page.paginator.ELLIPSIS else url(int(n)),
                "current": n == page.number,
            }
            for n in numbers
        ],
        "first": page.start_index(),
        "last": page.end_index(),
        "total": page.paginator.count,
        # phones: the list URL without a page (the scroll window appends &page=N), and this page
        "page_url": link(None),
        "number": page.number,
        "pages": page.paginator.num_pages,
        "key": key,
        "per_page": str(per_page),
        "choices": PER_PAGE_CHOICES,
        "next_url": next_url,
    }


def paginate(user: User, qs: Any, key: str, page_param: str | None) -> tuple[Page, int]:
    """The page of `qs` the user asked for, with their saved rows-per-page (`<key>.per_page`).
    A junk or too-large page number gives a valid page."""
    per_page = int(portal_services.get_preference(user, f"{key}.per_page"))
    return Paginator(qs, per_page).get_page(page_param), per_page


# a searchable dropdown that loads its options from the server (combo.js, `data-combo-src`) asks for
# this many at a time
OPTIONS_PER_PAGE = 20


def option_page(rows: Any, page_param: str | None) -> dict[str, Any]:
    """One page of a server-loaded dropdown (rows of {id, name}, ordered) as JSON data:
    {results: [{id, name}], page, pages, per_page, total}. A junk page number is page 1; one past
    the end (the list shrank since the last page) has no results. Two queries (count + page)."""
    paginator = Paginator(rows, OPTIONS_PER_PAGE)
    meta = {"pages": paginator.num_pages, "per_page": OPTIONS_PER_PAGE, "total": paginator.count}
    try:
        page = paginator.page(page_param or 1)
    except PageNotAnInteger:
        page = paginator.page(1)
    except EmptyPage:
        return {"results": [], "page": 0, **meta}
    rows_ = [{"id": r["id"], "name": r["name"]} for r in page.object_list]
    return {"results": rows_, "page": page.number, **meta}


def query_string(params: dict[str, Any], **extra: Any) -> str:
    """`params` plus overrides as a query string; empty values are left out."""
    merged = {**params, **extra}
    return urlencode({k: v for k, v in merged.items() if v not in (None, "")})
