"""Shop and live-search views: parse the query string, call the selectors, render (D0008)."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_vary_headers
from django.utils.translation import get_language

from ..forms import ShopFilterForm, SuggestForm
from ..selectors.shop import SORTS, shop_page, suggest


def _lang() -> str:
    return "en" if (get_language() or "it").startswith("en") else "it"


def _vary(response: HttpResponse) -> HttpResponse:
    patch_vary_headers(response, ("HX-Request", "HX-History-Restore-Request"))
    return response


def shop(request: HttpRequest) -> HttpResponse:
    query = ShopFilterForm(request.GET).to_query()
    # Back / forward with historyCacheSize 0 refetches with both headers: it needs the full page.
    fragment = (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-History-Restore-Request") != "true"
    )
    more = fragment and query.page > 1 and request.GET.get("more") == "1"
    result = shop_page(query, lang=_lang(), only_page=more)
    context = {
        "page_key": "shop",
        "query": query,
        "result": result,
        "facets": result.facets,
        "next_page": result.page + 1,
        "sorts": SORTS,
        "oob": fragment,  # filter requests also refresh the counts, badge and button label
    }
    if more:
        template = "storefront/shop/_grid_page.html"
    elif fragment:
        template = "storefront/shop/_results.html"
    else:
        template = "storefront/shop/page.html"
    return _vary(render(request, template, context))


def search_suggest(request: HttpRequest) -> HttpResponse:
    text = SuggestForm(request.GET).text()
    if len(text) < 2:
        return _vary(HttpResponse(""))
    cards = suggest(text, lang=_lang())
    return _vary(render(request, "storefront/partials/_suggest.html", {"cards": cards, "q": text}))
