"""What search engines may index (plan-015 C6).

Only the shop's public pages (home, shop, product, the content pages) are for search results.
Everything else is private: the staff portal, the logins, the admin, the customer's own pages
(cart, checkout, orders, account, wishlist) and the JSON endpoints.

Two layers, because robots.txt is only a request:
- `/robots.txt` asks crawlers to stay out of the private paths. It never names the admin URL:
  anyone can read the file, and the admin path is kept unguessable (`ADMIN_URL`).
- `RobotsTagMiddleware` answers every private path with `X-Robots-Tag: noindex, nofollow`, so a
  page linked from elsewhere is still kept out of the results, and a template that forgets its
  `<meta name="robots">` is covered too.

The storefront paths are translated (IT / EN), so they are built from the URL names.
"""

from collections.abc import Callable
from functools import cache

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from django.utils import translation
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from . import host_paths
from .hosts import Face, face, split_enabled

NOINDEX = "noindex, nofollow"

# Outside the language prefix: listed in robots.txt as they are.
SITE_PRIVATE = ("/portal/", "/accounts/", "/payments/", "/fulfilment/", "/i18n/")

# The customer's own pages, per language. A name with a placeholder argument stands for every
# path under it (all of an order's pages: pay, receipt, reorder, cancel request).
_STOREFRONT_PRIVATE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("storefront:cart", ()),
    ("storefront:checkout", ()),
    ("storefront:order", ("0",)),
    ("storefront:order_link", ()),
    ("storefront:login", ()),
    ("storefront:account", ()),
    ("storefront:wishlist", ()),
    ("storefront:search_suggest", ()),
)


def _prefix(name: str, args: tuple[str, ...]) -> str:
    path = reverse(name, args=args)
    if args:  # "/it/ordine/0/" -> "/it/ordine/"
        path = path[: path.rindex(f"/{args[0]}/") + 1]
    return path


@cache
def storefront_private() -> tuple[str, ...]:
    """The private storefront path prefixes in every language; none inside another one."""
    found: dict[str, None] = {}
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            for name, args in _STOREFRONT_PRIVATE:
                found[_prefix(name, args)] = None
    return tuple(p for p in found if not any(p != q and p.startswith(q) for q in found))


@cache
def _noindex_prefixes() -> tuple[str, ...]:
    admin = "/" + settings.ADMIN_URL.strip("/") + "/"
    return (*SITE_PRIVATE, admin, "/healthz", *storefront_private())


def is_private(path: str) -> bool:
    return path.startswith(_noindex_prefixes())


@require_safe
@cache_control(public=True, max_age=3600)
def robots_txt(request: HttpRequest) -> HttpResponse:
    # With the portal on its own address the shop does not mention it.
    site = [p for p in SITE_PRIVATE if not (split_enabled() and p == "/portal/")]
    lines = ["User-agent: *", *(f"Disallow: {p}" for p in (*site, *storefront_private()))]
    lines += ["", f"Sitemap: {settings.SITE_URL.rstrip('/')}{reverse('sitemap')}"]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


class RobotsTagMiddleware:
    """`X-Robots-Tag: noindex, nofollow` on every private path (pages, files, JSON, redirects)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        here, path = face(request), request.path_info
        private = here is Face.PORTAL or is_private(path)
        if here is Face.SHOP and host_paths.staff_only(path):
            private = False  # an ordinary 404 there: nothing says that the address means something
        if settings.DEMO_SITE:
            private = True  # the whole test site stays out of search engines
        if private and "X-Robots-Tag" not in response:
            response["X-Robots-Tag"] = NOINDEX
        return response
