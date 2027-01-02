"""Shop and live-search views: parse the query string, call the selectors, render (D0008)."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_vary_headers
from django.utils.translation import get_language

from apps.marketing.offer_selectors import ActiveOffer

from ..context_processors import shell_for
from ..forms import ShopFilterForm, SuggestForm
from ..selectors.shop import SORTS, shop_page, suggest
from ..shop_filters import filter_tags, shop_title


def _lang() -> str:
    return "en" if (get_language() or "it").startswith("en") else "it"


def _vary(response: HttpResponse) -> HttpResponse:
    patch_vary_headers(response, ("HX-Request", "HX-History-Restore-Request"))
    return response


def _banner(selected: str, offers: tuple[ActiveOffer, ...]) -> ActiveOffer | None:
    """The offer shown above the grid: the chosen one, or the first one for "all"."""
    if not selected:
        return None
    return next((o for o in offers if selected in {"all", o.slug}), None)


def shop(request: HttpRequest) -> HttpResponse:
    # Back / forward with historyCacheSize 0 refetches with both headers: it needs the full page.
    fragment = (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-History-Restore-Request") != "true"
    )
    more = fragment and request.GET.get("more") == "1"
    # One query, shared with the header link; a "Show more" page without `offer=` never needs it.
    needs_offers = not more or "offer" in request.GET
    offers = shell_for(request).active_offers if needs_offers else ()
    query = ShopFilterForm(request.GET, offers=[o.slug for o in offers]).to_query()
    more = more and query.page > 1
    result = shop_page(query, lang=_lang(), only_page=more, offers=offers)
    context = {
        "page_key": "shop",
        "query": query,
        "result": result,
        "facets": result.facets,
        "next_page": result.page + 1,
        "sorts": SORTS,
        "banner": _banner(query.offer, offers),
        "oob": fragment,  # filter requests also refresh the counts, badge and button label
    }
    if result.facets is not None:
        context["tags"] = filter_tags(query, result.facets, request.GET)
        context["title"] = shop_title(query, result.facets)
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
