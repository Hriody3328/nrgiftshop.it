"""The preview of the page editor (plan-009 slice B, AC12). The POST builds what a save would
store (sanitised) and renders the storefront's own `_page.html` into an iframe document. It writes
nothing and always answers 200."""

from collections.abc import Iterable
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import translation
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.content import page_selectors
from apps.content.errors import PageNotFound
from apps.content.page_models import Page, PageKind
from apps.content.page_presenter import PageContent, PageView, VersionMeta, view_of
from apps.content.services.pages import clean_input
from apps.portal.orders.views import protect
from apps.shop.selectors import get_settings

from .forms_pages import input_from

_ID_LEN = 17


def frame_doc(request: HttpRequest, view: PageView) -> str:
    """A whole storefront document for the iframe's `srcdoc`."""
    with translation.override(view.lang):
        return render_to_string("portal/pages/_frame.html", {"pg": view}, request=request)


def preview_context(
    request: HttpRequest,
    content: PageContent,
    *,
    key: str,
    kind: str,
    lang: str = "it",
    version: VersionMeta | None = None,
    lang_switch: bool = True,
    warnings: Iterable[str] = (),
    errors: Iterable[str] = (),
) -> dict[str, Any]:
    """The context of `_preview.html` and `_warns.html`."""
    view = view_of(
        content,
        key=key,
        kind=kind,
        lang=lang,
        shop=get_settings(),
        version=version,
    )
    return {
        "pv": {
            "doc": frame_doc(request, view),
            "lang": view.lang,
            "lang_switch": lang_switch,
            "warnings": list(warnings),
            "errors": list(errors),
        }
    }


def posted_lang(request: HttpRequest) -> str:
    return "en" if request.POST.get("pv_lang") == "en" else "it"


def _saved(raw: str) -> Page | None:
    if not (raw.isascii() and raw.isdigit() and len(raw) <= _ID_LEN):
        return None
    try:
        return page_selectors.get_page(int(raw))
    except PageNotFound:
        return None


@require_role(Role.OWNER)
@require_POST
def page_preview(request: HttpRequest) -> HttpResponse:
    """Always 200. Writes nothing."""
    page = _saved(request.POST.get("page", ""))
    kind, key = (page.kind, page.key) if page else (PageKind.CUSTOM.value, "")
    cleaned = clean_input(input_from(request.POST), kind=kind, key=key)
    context = preview_context(
        request,
        cleaned.content,
        key=key,
        kind=kind,
        lang=posted_lang(request),
        warnings=cleaned.warnings,
        errors=[m for found in cleaned.errors.values() for m in found],
    )
    context["oob"] = True  # the warnings go to the page's live region, outside the swapped area
    return protect(render(request, "portal/pages/_preview.html", context))
