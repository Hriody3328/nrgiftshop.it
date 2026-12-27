"""Pages: the list, New, Edit and the suggested text (plan-009 slice B, owner only).

Thin: parse, call `apps.content` selectors / services, render. The services decide what is allowed
and re-check the owner inside their transaction."""

from datetime import datetime
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.content import live_fields, page_html, page_rules, page_selectors
from apps.content.errors import NotOwner, PageError, PageInvalid, PageNotFound, StalePage
from apps.content.page_models import Page, PageKind, SystemKey
from apps.content.page_presenter import FOOTER_MAX, content_of_page, page_url
from apps.content.services import pages as svc
from apps.portal.orders import present
from apps.portal.orders.views import protect, see_other
from apps.portal.stock.forms import clean_q
from apps.portal.stock.pager import numbered_pager, query_string
from apps.portal.stock.views_purchases import _with_query
from apps.shop.selectors import get_settings

from .forms_banners import parse_stamp
from .forms_pages import TEXT_FIELDS, PageForm, faq_rows, initial_of
from .views_page_preview import posted_lang, preview_context

PAGE_SIZE = 50
PILLS = {"ok": "", "warn": " warn", "off": " off"}  # PageStatus.tone -> .p-pill class
_FOOTER_KEYS = (SystemKey.FAQ, SystemKey.SHIPPING, SystemKey.RETURNS)


# --- shared by the page view modules --------------------------------------------------------------
def page_or_404(page_id: int) -> Page:
    try:
        return page_selectors.get_page(page_id)
    except PageNotFound:
        raise Http404("No such page") from None


def fail(request: HttpRequest, exc: PageError | NotOwner) -> None:
    """A service refusal as a message. A missing page is a 404, a permission error a 403."""
    if isinstance(exc, PageNotFound):
        raise Http404(exc.message)
    if isinstance(exc, NotOwner):
        raise PermissionDenied
    messages.error(request, exc.message)


def edit_url(page_id: int) -> str:
    return reverse("portal:page_edit", kwargs={"page_id": page_id})


def label_of(page: Page) -> str:
    if page.kind == PageKind.SYSTEM:
        return str(SystemKey(page.key).label)
    return page.title_it or page.slug


def address_of(page: Page) -> str:
    """The Italian storefront path."""
    return page_url(page.kind, page.key or page.slug, "it")


def status_of(page: Page, now: datetime) -> page_rules.PageStatus:
    live, scheduled = page_selectors.version_summary([page.pk], now)[page.pk]
    return page_rules.display(page, live, scheduled)


def content_input(page: Page) -> svc.PageInput:
    """The stored draft as service input (for its editor warnings)."""
    content = content_of_page(page)
    return svc.PageInput(
        faq=tuple(svc.FaqInput(i.q_it, i.q_en, i.a_it, i.a_en) for i in content.faq),
        lead_image_id=content.lead_image_id,
        **{name: getattr(content, name) for name in TEXT_FIELDS},
    )


def draft_warnings(page: Page) -> tuple[str, ...]:
    return svc.clean_input(content_input(page), kind=page.kind, key=page.key).warnings


# --- list -----------------------------------------------------------------------------------------
def _row(page: Page, live: Any, scheduled: Any) -> dict[str, Any]:
    status = page_rules.display(page, live, scheduled)
    return {
        "page": page,
        "label": label_of(page),
        "url": edit_url(page.pk),
        "address": address_of(page),
        "status": status,
        "pill": PILLS[status.tone],
    }


def _missing(key: str) -> dict[str, Any]:
    """A system row that is not in the database shows as empty, without a link."""
    status = page_rules.display(Page(kind=PageKind.CUSTOM), None, None)
    return {
        "page": None,
        "label": str(SystemKey(key).label),
        "url": "",
        "address": page_url(PageKind.SYSTEM, key, "it"),
        "status": status,
        "pill": PILLS[status.tone],
    }


def _footer_count(now: datetime) -> int:
    return sum(
        row.key in _FOOTER_KEYS if row.kind == PageKind.SYSTEM else row.in_footer
        for row in page_selectors.page_links(now).rows
    )


@require_role(Role.OWNER)
@require_GET
def page_list(request: HttpRequest) -> HttpResponse:
    q = clean_q(request.GET.get("q"), limit=page_selectors.MAX_SEARCH)
    now = timezone.now()
    system = {p.key: p for p in page_selectors.system_pages()}
    found = Paginator(page_selectors.custom_pages(q), PAGE_SIZE).get_page(request.GET.get("page"))
    custom = list(found.object_list)
    total = page_selectors.custom_pages().count() if q else found.paginator.count
    summary = page_selectors.version_summary([p.pk for p in (*system.values(), *custom)], now)
    list_url = reverse("portal:pages")
    base = {"q": q}

    def link(number: int | None) -> str:
        return _with_query(list_url, query_string(base, page=number))

    context: dict[str, Any] = {
        "system_rows": [
            _row(system[key], *summary[system[key].pk]) if key in system else _missing(key)
            for key in SystemKey.values
        ],
        "rows": [_row(p, *summary[p.pk]) for p in custom],
        "total": len(SystemKey.values) + total,
        "page": found,
        "pager": numbered_pager(
            found,
            link,
            key="",
            per_page=PAGE_SIZE,
            next_url=_with_query(list_url, query_string(base)),
        ),
        "q": q,
        "list_url": list_url,
        "footer_full": _footer_count(now) > FOOTER_MAX,
    }
    response = render(request, "portal/pages/list.html", context)
    patch_vary_headers(response, ("HX-Request",))
    return protect(response)


# --- New / Edit -----------------------------------------------------------------------------------
def _live_values() -> list[dict[str, str]]:
    values = live_fields.values_for(get_settings(), "it")
    return [
        {"name": t.name, "label": t.label, "value": page_html.text_of(values[t.name])}
        for t in live_fields.TOKENS
    ]


def _link_targets(now: datetime) -> list[dict[str, str]]:
    """ "Page on this site" of the link dialog: the fixed pages, then the live shop pages."""

    def path(name: str, lang: str) -> str:
        with translation.override(lang):
            return reverse(name)

    targets = [
        {"label": label, "it": path(name, "it"), "en": path(name, "en")}
        for label, name in (
            ("Home", "storefront:home"),
            ("Shop", "storefront:shop"),
            ("Contact", "storefront:contact"),
        )
    ]
    always = (SystemKey.ABOUT, SystemKey.PRIVACY, SystemKey.TERMS)
    live = {r.key for r in page_selectors.page_links(now).rows if r.kind == PageKind.SYSTEM}
    targets += [
        {
            "label": str(SystemKey(key).label),
            "it": page_url(PageKind.SYSTEM, key, "it"),
            "en": page_url(PageKind.SYSTEM, key, "en"),
        }
        for key in SystemKey.values
        if key in always or key in live
    ]
    return targets


def _form_page(
    request: HttpRequest,
    form: PageForm,
    page: Page | None,
    *,
    status: int = 200,
    alert: str = "",
    stale: bool = False,
    cleaned: svc.CleanedInput | None = None,
) -> HttpResponse:
    """`cleaned` = what was posted, sanitised: a refused save shows it, never the raw text."""
    kind = page.kind if page else PageKind.CUSTOM.value
    key = page.key if page else ""
    spec = page_rules.SYSTEM_PAGES.get(key)
    now = timezone.now()
    shown = status_of(page, now) if page else page_rules.display(Page(kind=kind), None, None)
    if cleaned is not None:
        content, warnings = cleaned.content, cleaned.warnings
        form.show(content)
        lang = posted_lang(request)
    else:
        content = content_of_page(page) if page else svc.PageContent()
        warnings = draft_warnings(page) if page else ()
        lang = "it"
    errors = set(form.errors) if form.is_bound else set()
    if any(e.endswith("_en") for e in errors) and not any(e.endswith("_it") for e in errors):
        lang = "en"
    live = shown.live_number is not None
    context: dict[str, Any] = {
        "form": form,
        "o": page,
        "label": label_of(page) if page else "New page",
        "custom": kind == PageKind.CUSTOM,
        "is_faq": key == SystemKey.FAQ,
        "is_about": key == SystemKey.ABOUT,
        "legal": bool(spec and spec.legal),
        "status": shown,
        "pill": PILLS[shown.tone],
        "alert": alert,
        "stale": stale,
        "lang": lang,
        "faq_rows": faq_rows(content) if key == SystemKey.FAQ else [],
        "tokens": _live_values(),
        "link_targets": _link_targets(now),
        "lead": content.lead_image,
        "starter": bool(page and spec and not page.draft_digest),
        "slug_locked": bool(page and page.first_published_at),
        "action": edit_url(page.pk) if page else reverse("portal:page_new"),
        "back_url": reverse("portal:pages"),
        "site_url": address_of(page) if page and (live or (spec and spec.builtin_template)) else "",
        **preview_context(request, content, key=key, kind=kind, lang=lang, warnings=warnings),
    }
    return protect(render(request, "portal/pages/form.html", context, status=status))


def _saved(request: HttpRequest, page: Page, warnings: tuple[str, ...]) -> HttpResponse:
    if warnings:
        messages.warning(request, " ".join(f"{w.rstrip('.')}." for w in warnings))
    if request.POST.get("intent") == "publish":
        return see_other(reverse("portal:page_publish", kwargs={"page_id": page.pk}))
    messages.success(request, "Draft saved.")
    return see_other(edit_url(page.pk))


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def page_new(request: HttpRequest) -> HttpResponse:
    if request.method == "GET":
        return _form_page(request, PageForm(), None)
    form = PageForm(request.POST)
    refused: dict[str, Any] = {}
    if form.is_valid():
        try:
            saved = svc.create_custom_page(
                actor=present.current_user(request), data=form.to_input()
            )
            return _saved(request, saved.page, saved.warnings)
        except PageInvalid as exc:
            form.put_errors(exc.errors)
            refused = {"status": 422}
        except (PageError, NotOwner) as exc:
            fail(request, exc)
            refused = {"status": exc.status}
    cleaned = svc.clean_input(form.to_input(), kind=PageKind.CUSTOM, key="")
    return _form_page(request, form, None, cleaned=cleaned, **(refused or {"status": 422}))


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def page_edit(request: HttpRequest, page_id: int) -> HttpResponse:
    page = page_or_404(page_id)
    if request.method == "GET":
        return _form_page(request, PageForm(initial=initial_of(page)), page)
    form = PageForm(request.POST)
    refused: dict[str, Any] = {"status": 422}
    if form.is_valid():
        loaded_at = parse_stamp(form.cleaned_data["loaded_at"])
        try:
            if loaded_at is None:
                raise StalePage()
            saved = svc.save_draft(
                page_id,
                actor=present.current_user(request),
                loaded_at=loaded_at,
                data=form.to_input(),
            )
            return _saved(request, saved.page, saved.warnings)
        except PageInvalid as exc:
            form.put_errors(exc.errors)
        except StalePage as exc:
            refused = {"status": exc.status, "alert": exc.message, "stale": True}
        except (PageError, NotOwner) as exc:
            fail(request, exc)
            refused = {"status": exc.status}
    page = page_or_404(page_id)  # the service changed nothing: show the stored row
    cleaned = svc.clean_input(form.to_input(), kind=page.kind, key=page.key)
    return _form_page(request, form, page, cleaned=cleaned, **refused)


@require_role(Role.OWNER)
@require_POST
def page_starter(request: HttpRequest, page_id: int) -> HttpResponse:
    loaded_at = parse_stamp(request.POST.get("loaded_at", ""))
    try:
        if loaded_at is None:
            raise StalePage()
        svc.load_starter(page_id, actor=present.current_user(request), loaded_at=loaded_at)
    except (PageError, NotOwner) as exc:
        fail(request, exc)
    else:
        messages.success(request, "Suggested text loaded into the draft.")
    return see_other(edit_url(page_id))
