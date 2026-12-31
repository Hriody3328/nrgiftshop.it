"""Home page and the "Novità" block fragment. Views parse, call a selector and render."""

import re
from urllib.parse import urlencode

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.utils.translation import get_language

from apps.storefront import seo
from apps.storefront.context_processors import shell_for
from apps.storefront.selectors.home import home_banners, home_sections, new_block

_SLUG = re.compile(r"[-\w]{1,160}")


def _lang() -> str:
    return "en" if (get_language() or "it").startswith("en") else "it"


def home(request: HttpRequest) -> HttpResponse:
    offers = shell_for(request).active_offers  # shared with the strip and the menu dot
    sections = home_sections(_lang(), offers)
    return render(
        request,
        "storefront/home.html",
        {
            "page_key": "home",
            "s": sections,
            "banners": home_banners(_lang(), sections),
            "page_ld": [seo.json_ld(seo.shop_ld(shell_for(request).shop))],
        },
    )


def home_new(request: HttpRequest) -> HttpResponse:
    """HTMX: the Novità block for one category. Without HTMX: the shop filtered on new products."""
    value = request.GET.get("cat", "")
    cat = value if _SLUG.fullmatch(value) else ""
    response: HttpResponse
    if request.headers.get("HX-Request"):
        response = render(
            request, "storefront/home/_new_grid.html", {"new": new_block(_lang(), cat)}
        )
    else:
        query = {"new": "1", **({"cat": cat} if cat else {})}
        response = HttpResponseRedirect(f"{reverse('storefront:shop')}?{urlencode(query)}")
    patch_vary_headers(response, ["HX-Request"])
    return response
