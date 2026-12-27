"""Content pages (plan-009): the version in force; before the first one, About, Privacy and Terms
show their built-in template and every other page is 404."""

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone, translation
from django.views.decorators.http import require_safe

from apps.content import page_selectors
from apps.content.page_models import PageKind, PageVersion, SystemKey
from apps.content.page_presenter import content_of_version, meta_of, view_of
from apps.content.page_rules import SYSTEM_PAGES

from ..context_processors import shell_for


def _page(request: HttpRequest, version: PageVersion, *, key: str, kind: str) -> HttpResponse:
    view = view_of(
        content_of_version(version),
        key=key,
        kind=kind,
        lang=translation.get_language(),
        shop=shell_for(request).shop,
        version=meta_of(version),
    )
    return render(request, "storefront/page.html", {"pg": view, "page_key": key or "page"})


def _system(request: HttpRequest, key: str) -> HttpResponse:
    version = page_selectors.live_system_page(key, timezone.now())
    if version is not None:
        return _page(request, version, key=key, kind=PageKind.SYSTEM)
    builtin = SYSTEM_PAGES[key].builtin_template
    if not builtin:
        raise Http404
    return render(request, builtin, {"page_key": key})


@require_safe
def about(request: HttpRequest) -> HttpResponse:
    return _system(request, SystemKey.ABOUT.value)


@require_safe
def privacy(request: HttpRequest) -> HttpResponse:
    return _system(request, SystemKey.PRIVACY.value)


@require_safe
def terms(request: HttpRequest) -> HttpResponse:
    return _system(request, SystemKey.TERMS.value)


@require_safe
def system_page(request: HttpRequest, key: str) -> HttpResponse:
    return _system(request, key)


@require_safe
def custom_page(request: HttpRequest, slug: str) -> HttpResponse:
    version = page_selectors.live_custom_page(slug, timezone.now())
    if version is None:
        raise Http404
    return _page(request, version, key="", kind=PageKind.CUSTOM)
