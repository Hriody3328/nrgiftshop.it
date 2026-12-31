"""The pages of /sitemap.xml: every public page in both languages (plan-015)."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from django.conf import settings
from django.urls import reverse
from django.utils import timezone, translation

from apps.catalogue.public_selectors import nav_terms, public_products
from apps.content.page_models import PageKind
from apps.content.page_rules import SYSTEM_PAGES
from apps.content.page_selectors import page_links

MAX_URLS = 50_000  # the protocol's limit for one file

# Pages that always answer; the content pages without a built-in text join when they are live.
_ALWAYS = ("home", "shop", "about", "contact", "privacy", "terms")


@dataclass(frozen=True)
class SitemapPage:
    paths: dict[str, str]  # language -> path
    lastmod: date | None = None


def _in_each_language(path_for: Callable[[str], str]) -> dict[str, str]:
    paths = {}
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            paths[code] = path_for(code)
    return paths


def _named(name: str, *args: str) -> dict[str, str]:
    return _in_each_language(lambda _code: reverse(name, args=args))


def _filtered(key: str, slug: str) -> dict[str, str]:
    return _in_each_language(lambda _code: f"{reverse('storefront:shop')}?{key}={slug}")


def _product_paths(slugs: dict[str, str]) -> dict[str, str]:
    return _in_each_language(lambda code: reverse("storefront:product", args=[slugs[code]]))


def sitemap_pages(now: datetime | None = None) -> list[SitemapPage]:
    """Fixed pages, live content pages, categories and occasions with products, products.
    4 queries, whatever the size of the catalogue."""
    pages = [SitemapPage(_named(f"storefront:{name}")) for name in _ALWAYS]
    always = {f"storefront:{name}" for name in _ALWAYS}
    # Custom pages: only those the owner links in the footer (`page_links`); one that is live but
    # linked nowhere is not advertised here either.
    for row in page_links(now or timezone.now()).rows:
        if row.kind == PageKind.SYSTEM:
            name = SYSTEM_PAGES[row.key].url_name
            if name not in always:
                pages.append(SitemapPage(_named(name)))
        else:
            pages.append(SitemapPage(_named("storefront:custom_page", row.slug)))
    terms = nav_terms()
    pages += [SitemapPage(_filtered("cat", t.slug)) for t in terms.categories if t.count]
    pages += [SitemapPage(_filtered("occ", t.slug)) for t in terms.occasions if t.count]
    room = MAX_URLS // len(settings.LANGUAGES) - len(pages)
    products = public_products().order_by("id").values_list("slug_it", "slug_en", "updated_at")
    for slug_it, slug_en, updated_at in products[:room]:
        paths = _product_paths({"it": slug_it, "en": slug_en})
        pages.append(SitemapPage(paths, timezone.localdate(updated_at)))
    return pages
