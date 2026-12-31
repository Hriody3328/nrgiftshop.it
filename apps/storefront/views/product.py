"""Product page: parse, call the selector, render (F4, F9)."""

from django.http import Http404, HttpRequest, HttpResponse, HttpResponsePermanentRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import get_language
from django.views.decorators.http import require_safe

from apps.catalogue.public_selectors import find_public_product
from apps.storefront import seo
from apps.storefront.context_processors import shell_for
from apps.storefront.selectors.product import product_page


def _variant_param(request: HttpRequest) -> int | None:
    """`?v=<variant id>`; anything that is not a short integer is ignored (S6)."""
    raw = request.GET.get("v", "")
    return int(raw) if raw.isdecimal() and raw.isascii() and len(raw) <= 9 else None


@require_safe
def product(request: HttpRequest, slug: str) -> HttpResponse:
    lang = (get_language() or "it")[:2]
    found, canonical = find_public_product(slug, lang)
    if found is None:
        raise Http404
    variant_id = _variant_param(request)
    if canonical is not None:
        # The other language's slug: 301 to this language's URL, built with reverse().
        url = reverse("storefront:product", kwargs={"slug": canonical})
        if variant_id is not None:
            url = f"{url}?v={variant_id}"
        return HttpResponsePermanentRedirect(url)
    page = product_page(found, lang=lang, variant_id=variant_id)
    return render(
        request,
        "storefront/product/page.html",
        {
            "page": page,
            "alternate_paths": page.alternate_paths,
            "share_image": page.images[page.main_index].image_url if page.images else "",
            "page_ld": [
                seo.json_ld(seo.product_ld(page, shell_for(request).shop)),
                seo.json_ld(seo.breadcrumb_ld(page)),
            ],
        },
    )
