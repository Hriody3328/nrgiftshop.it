"""Publish, History, one version, Restore, Withdraw and Delete (plan-009 slice B, owner only). GET
shows the confirm page; POST calls the service and answers 303."""

from datetime import datetime
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.content import page_html, page_rules, page_selectors
from apps.content.errors import (
    NotOwner,
    PageError,
    PageInvalid,
    PageNotFound,
    PageStateError,
    StalePage,
)
from apps.content.page_models import Page, PageKind, PageVersion, SystemKey
from apps.content.page_presenter import content_of_page, content_of_version, meta_of
from apps.content.services import pages as svc
from apps.portal.orders import present
from apps.portal.orders.views import protect, see_other

from .forms_banners import parse_stamp
from .forms_pages import PublishForm
from .views_page_preview import preview_context
from .views_pages import (
    PILLS,
    draft_warnings,
    edit_url,
    fail,
    label_of,
    page_or_404,
    status_of,
)

# version_status -> (label, pill class)
VERSION_STATUS = {
    "live": ("Live", ""),
    "scheduled": ("Scheduled", " warn"),
    "past": ("Past", " off"),
    "withdrawn": ("Withdrawn", " off"),
}


def _when(value: datetime) -> str:
    return date_format(timezone.localtime(value), "j M Y H:i")


def _url(name: str, page_id: int, number: int | None = None) -> str:
    kwargs = {"page_id": page_id}
    if number is not None:
        kwargs["number"] = number
    return reverse(f"portal:{name}", kwargs=kwargs)


def _version_or_404(request: HttpRequest, page_id: int, number: int) -> PageVersion:
    try:
        return page_selectors.get_version(page_id, number)
    except PageNotFound as exc:
        fail(request, exc)
        raise  # not reached: fail() answers 404


# --- publish --------------------------------------------------------------------------------------
def _scheduled_note(version: PageVersion, start: datetime | None) -> str:
    """`start` = when the new version would start; None while the date is not posted yet."""
    head = f"Version {version.number} starts on {_when(version.effective_from)}"
    if start is None:
        tail = "and will replace this one then. With a later date here, it shows until then"
    elif version.effective_from > start:
        tail = "and will replace this one then"
    elif version.effective_from < start:
        tail = "and will show until this one starts"
    else:  # the same minute: the higher number wins
        tail = "too: this one will show instead"
    return f"{head} {tail} (withdraw it in History)."


def _publish_warnings(page: Page, now: datetime, start: datetime | None) -> list[str]:
    content = content_of_page(page)
    is_faq = page.key == SystemKey.FAQ
    texts = [content.body_it, content.body_en]
    texts += [t for item in content.faq for t in (item.a_it, item.a_en)]
    lines = []
    if any(page_rules.has_draft_marker(page_html.text_of(t)) for t in texts):
        lines.append("The DRAFT / BOZZA note is still in the text.")
    if is_faq:
        no_english = any(not i.q_en or page_html.is_empty(i.a_en) for i in content.faq)
    else:
        no_english = page_html.is_empty(content.body_en)
    if no_english or not content.title_en:
        lines.append("Some English text is empty: the Italian text is shown instead.")
    lines += [w for w in draft_warnings(page) if w.startswith("Unknown live field")]
    lines += [
        _scheduled_note(v, start)
        for v in reversed(page_selectors.versions_of(page.pk))
        if page_rules.version_status(v, None, now) == "scheduled"
    ]
    return lines


def _publish_page(
    request: HttpRequest,
    page: Page,
    form: PublishForm,
    *,
    status: int = 200,
    errors: list[str] | None = None,
) -> HttpResponse:
    now = timezone.now()
    newest = page_selectors.versions_of(page.pk).first()
    number = newest.number + 1 if newest else 1
    spec = page_rules.SYSTEM_PAGES.get(page.key)
    shown = status_of(page, now)
    start = None
    if form.is_bound and "effective_from" not in form.errors:
        start = max(form.cleaned_data.get("effective_from") or now, now)
    # A refused POST keeps the stamp it was sent with: a draft saved meanwhile stays refused until
    # the owner opens the confirm page again.
    loaded_at = form.data.get("loaded_at", "") if form.is_bound else page.updated_at.isoformat()
    context: dict[str, Any] = {
        "kind": "publish",
        "question": "Publish this page?",
        "o": page,
        "label": label_of(page),
        "status": shown,
        "pill": PILLS[shown.tone],
        "number": number,
        "code": page_rules.code_for(page, number),
        "stamped": bool(spec and spec.stamped),
        "warnings": _publish_warnings(page, now, start),
        "errors": errors or [],
        "form": form,
        "loaded_at": loaded_at,
        "review_url": _url("page_publish", page.pk) if status == 409 else "",
        "action": _url("page_publish", page.pk),
        "back_url": edit_url(page.pk),
        "button": "Publish",
        "button_class": "btn-primary",
        **preview_context(
            request, content_of_page(page), key=page.key, kind=page.kind, lang_switch=False
        ),
    }
    return protect(render(request, "portal/pages/confirm.html", context, status=status))


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def page_publish(request: HttpRequest, page_id: int) -> HttpResponse:
    page = page_or_404(page_id)
    if request.method == "GET":
        return _publish_page(request, page, PublishForm())
    form = PublishForm(request.POST)
    if not form.is_valid():
        return _publish_page(request, page, form, status=422, errors=["Enter a valid date."])
    loaded_at = parse_stamp(form.cleaned_data["loaded_at"])
    try:
        if loaded_at is None:
            raise StalePage()
        version = svc.publish_page(
            page_id,
            actor=present.current_user(request),
            loaded_at=loaded_at,
            effective_from=form.cleaned_data["effective_from"],
        )
    except PageInvalid as exc:
        lines = [m for found in exc.errors.values() for m in found]
        return _publish_page(request, page_or_404(page_id), form, status=422, errors=lines)
    except (StalePage, PageStateError) as exc:
        return _publish_page(request, page_or_404(page_id), form, status=409, errors=[exc.message])
    except (PageError, NotOwner) as exc:
        fail(request, exc)
        return see_other(edit_url(page_id))
    if version.effective_from > timezone.now():
        done = f"Version {version.number} goes live on {_when(version.effective_from)}."
    else:
        done = f"Version {version.number} is live."
    messages.success(request, done)
    return see_other(edit_url(page_id))


# --- history and one version ----------------------------------------------------------------------
def _version_rows(page: Page, versions: list[PageVersion], now: datetime) -> list[dict[str, Any]]:
    live = page_rules.pick_live(versions, now).get(page.pk)
    live_id = live.pk if live else None
    rows = []
    for version in versions:
        state = page_rules.version_status(version, live_id, now)
        label, pill = VERSION_STATUS[state]
        rows.append(
            {
                "v": version,
                "state": state,
                "status_label": label,
                "pill": pill,
                "url": _url("page_version", page.pk, version.number),
                "withdraw_url": _url("page_version_withdraw", page.pk, version.number),
            }
        )
    return rows


@require_role(Role.OWNER)
@require_GET
def page_history(request: HttpRequest, page_id: int) -> HttpResponse:
    page = page_or_404(page_id)
    builtin = []
    if page.key in (SystemKey.TERMS, SystemKey.PRIVACY):
        builtin = [str(settings.LEGAL_VERSION)]
        if page.key == SystemKey.PRIVACY:  # the contact form has its own code for the same text
            builtin.append(str(settings.CONTACT_PRIVACY_VERSION))
    context = {
        "o": page,
        "label": label_of(page),
        "rows": _version_rows(page, list(page_selectors.versions_of(page_id)), timezone.now()),
        "builtin": builtin,
        "back_url": edit_url(page.pk),
    }
    return protect(render(request, "portal/pages/history.html", context), form=False)


def _version_page(
    request: HttpRequest,
    page: Page,
    version: PageVersion,
    *,
    status: int = 200,
    alert: str = "",
    loaded_at: str | None = None,
) -> HttpResponse:
    """`loaded_at` = the refused stamp of a stale restore: no button, a link to the editor."""
    lang = "en" if request.GET.get("lang") == "en" else "it"
    versions = list(page_selectors.versions_of(page.pk))
    row = next(r for r in _version_rows(page, versions, timezone.now()) if r["v"].pk == version.pk)
    context: dict[str, Any] = {
        "o": page,
        "label": label_of(page),
        "row": row,
        "v": version,
        "alert": alert,
        "loaded_at": page.updated_at.isoformat() if loaded_at is None else loaded_at,
        "review_url": "" if loaded_at is None else edit_url(page.pk),
        "back_url": _url("page_history", page.pk),
        "restore_url": _url("page_version_restore", page.pk, version.number),
        **preview_context(
            request,
            content_of_version(version),
            key=page.key,
            kind=page.kind,
            lang=lang,
            version=meta_of(version),
            lang_switch=False,
        ),
    }
    return protect(render(request, "portal/pages/version.html", context, status=status))


@require_role(Role.OWNER)
@require_GET
def page_version(request: HttpRequest, page_id: int, number: int) -> HttpResponse:
    page = page_or_404(page_id)
    return _version_page(request, page, _version_or_404(request, page_id, number))


@require_role(Role.OWNER)
@require_POST
def page_version_restore(request: HttpRequest, page_id: int, number: int) -> HttpResponse:
    loaded_at = parse_stamp(request.POST.get("loaded_at", ""))
    try:
        if loaded_at is None:
            raise StalePage()
        svc.restore_version(
            page_id, number, actor=present.current_user(request), loaded_at=loaded_at
        )
    except StalePage as exc:
        page = page_or_404(page_id)
        version = _version_or_404(request, page_id, number)
        return _version_page(
            request,
            page,
            version,
            status=exc.status,
            alert=exc.message,
            loaded_at=request.POST.get("loaded_at", ""),
        )
    except (PageError, NotOwner) as exc:
        fail(request, exc)
        return see_other(edit_url(page_id))
    messages.success(request, f"Version {number} copied into the draft.")
    return see_other(edit_url(page_id))


# --- withdraw and delete --------------------------------------------------------------------------
def _withdraw_page(
    request: HttpRequest,
    page: Page,
    version: PageVersion,
    *,
    status: int = 200,
    errors: list[str] | None = None,
) -> HttpResponse:
    context = {
        "kind": "withdraw",
        "question": f"Withdraw scheduled version {version.number}?",
        "o": page,
        "label": label_of(page),
        "v": version,
        "errors": errors or [],
        "action": _url("page_version_withdraw", page.pk, version.number),
        "back_url": _url("page_history", page.pk),
        "button": "Withdraw",
        "button_class": "btn-danger",
    }
    return protect(render(request, "portal/pages/confirm.html", context, status=status))


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def page_version_withdraw(request: HttpRequest, page_id: int, number: int) -> HttpResponse:
    page = page_or_404(page_id)
    version = _version_or_404(request, page_id, number)
    if request.method == "GET":
        if version.withdrawn_at is not None or version.effective_from <= timezone.now():
            messages.error(request, "Only a scheduled version can be withdrawn.")
            return see_other(_url("page_history", page_id))
        return _withdraw_page(request, page, version)
    try:
        svc.withdraw_version(page_id, number, actor=present.current_user(request))
    except PageStateError as exc:
        return _withdraw_page(request, page, version, status=exc.status, errors=[exc.message])
    except (PageError, NotOwner) as exc:
        fail(request, exc)
        return see_other(_url("page_history", page_id))
    messages.success(request, f"Version {number} withdrawn.")
    return see_other(_url("page_history", page_id))


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def page_delete(request: HttpRequest, page_id: int) -> HttpResponse:
    page = page_or_404(page_id)
    if page.kind != PageKind.CUSTOM:
        messages.error(request, "A shop page cannot be deleted.")
        return see_other(edit_url(page_id))
    if request.method == "GET":
        context = {
            "kind": "delete",
            "question": "Delete this page?",
            "o": page,
            "label": label_of(page),
            "errors": [],
            "action": _url("page_delete", page.pk),
            "back_url": edit_url(page.pk),
            "button": "Delete",
            "button_class": "btn-danger",
        }
        return protect(render(request, "portal/pages/confirm.html", context))
    try:
        svc.delete_custom_page(page_id, actor=present.current_user(request))
    except (PageError, NotOwner) as exc:
        fail(request, exc)
        return see_other(edit_url(page_id))
    messages.success(request, "Page deleted.")
    return see_other(reverse("portal:pages"))
