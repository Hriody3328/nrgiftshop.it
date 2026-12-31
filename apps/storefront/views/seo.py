"""/sitemap.xml and /favicon.ico: outside the language prefix."""

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from ..selectors.sitemap import sitemap_pages
from ..seo import absolute


@require_safe
@cache_control(public=True, max_age=3600)
def sitemap(request: HttpRequest) -> HttpResponse:
    entries = []
    for page in sitemap_pages():
        links = [(code, absolute(path)) for code, path in page.paths.items()]
        default = absolute(page.paths[settings.LANGUAGE_CODE])
        entries += [
            {"loc": url, "links": links, "default": default, "lastmod": page.lastmod}
            for _code, url in links
        ]
    return render(
        request,
        "storefront/sitemap.xml",
        {"entries": entries},
        content_type="application/xml; charset=utf-8",
    )


@require_safe
@cache_control(public=True, max_age=86400)
def favicon(request: HttpRequest) -> HttpResponse:
    """Browsers and search engines also ask for it here, whatever the page's <link> says."""
    return HttpResponseRedirect(static("storefront/img/favicon.ico"))
