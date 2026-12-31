"""Coupons: the list, the read-only detail, New / Edit and Resume (owner, behind the password),
Pause, End now and the rows-per-page choice (plan-011 F9, K25, D2).

Thin: parse, call the selectors / services, render. The writes sit behind `require_role(owner)`
(outermost: staff get a 403 and never a password prompt) and a password gate: New / Edit use
`password_first(resume=…)` (owner 2026-12-31: like the offers, only the password opens in the
dialog and the form stays a page), Resume uses allauth `reauthentication_required()`, both
without `allow_get`. A POST that hit the password wall is replayed by allauth later, so the form
carries a signed issue time (`formage`): an old form, or one issued before the session's latest
password, writes nothing and comes back as a 422 page with the typed values and a fresh token.
The services decide what is allowed (owner re-check, stale guard, locked fields)."""

from dataclasses import replace
from datetime import datetime
from typing import Any

from allauth.account.decorators import reauthentication_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
)
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.marketing import selectors as sel
from apps.marketing.errors import (
    CouponNotFound,
    LockedField,
    MarketingError,
    PermissionDeniedError,
    StaleCoupon,
    ValidationFailed,
)
from apps.marketing.models import AppliesTo, Coupon, CouponKind, CouponStatus
from apps.marketing.services import coupons as svc
from apps.marketing.services.coupons import CouponInput
from apps.portal import services as portal_services
from apps.portal.orders import formage, present
from apps.portal.orders.views import protect, safe_next, see_other
from apps.portal.password_step import password_first
from apps.portal.services import InvalidPreferenceError
from apps.portal.stock.pager import numbered_pager, paginate
from apps.portal.views import PORTAL_ROLES

from . import texts
from .forms import ConfirmForm, CouponForm, ListQuery, product_labels
from .views_preview import preview_context, sample_subtotal

FORM_SCOPE = "coupon"
STATUS_CHIPS = (("", gettext_lazy("All")), *texts.STATUS_LABELS.items())
# the list cards (owner 2026-12-23: "the coupon list like the other lists"): one icon per status
STATUS_ICONS = {
    "": "ticket",
    "active": "check",
    "scheduled": "clock",
    "paused": "pause",
    "expired": "history",
    "used_up": "lock",
}
KIND_ICONS = {
    CouponKind.PERCENT: "percent",
    CouponKind.AMOUNT: "cash",
    CouponKind.FREE_SHIPPING: "truck",
}


def _clock(c: Coupon, now: datetime) -> dict[str, int] | None:
    """How much of the coupon's time has passed, in minutes, for the detail's bar (None: no end)."""
    if c.ends_at is None:
        return None
    total = max(int((c.ends_at - c.starts_at).total_seconds() // 60), 1)
    passed = int((now - c.starts_at).total_seconds() // 60)
    return {"total": total, "passed": min(max(passed, 0), total)}


def _issue(coupon_id: int | None = None) -> str:
    """A fresh signed issue time for the form, after the password in the dialog."""
    return formage.issue(FORM_SCOPE, str(coupon_id or "new"))


def fail(request: HttpRequest, exc: MarketingError) -> None:
    """Show a service refusal as a message. A permission error is a 403, never a message."""
    if isinstance(exc, PermissionDeniedError):
        raise PermissionDenied
    messages.error(
        request, texts.translate(exc.reasons[0]) if exc.reasons else _("Not allowed now.")
    )


# --- the list -----------------------------------------------------------------------------------
def _row(c: Any, now: Any, owner: bool) -> dict[str, Any]:
    status = sel.display_status(c.status, c.starts_at, c.ends_at, c.max_uses, c.uses_count, now)
    kwargs = {"coupon_id": c.pk}
    return {
        "id": c.pk,
        "code": sel.code_for_viewer(c.code, personal=c.personal, owner=owner),
        "name": c.name,
        "status": status,
        "status_label": texts.STATUS_LABELS[status],
        "status_class": texts.STATUS_CLASS[status],
        "kind_text": texts.kind_text(c.kind, c.value, c.max_discount),
        "kind_icon": KIND_ICONS.get(c.kind, "ticket"),
        "starts_at": c.starts_at,
        "ends_at": c.ends_at,
        "uses": c.uses_count,
        "max_uses": c.max_uses,
        "discount_given": c.discount_given or 0,
        "discount_pending": c.discount_pending or 0,
        "shipping_waived": c.shipping_waived_total or 0,
        # nothing given, nothing waiting: the cell shows a quiet dash (the amount stays for readers)
        "given_nil": not (c.discount_given or c.discount_pending or c.shipping_waived_total),
        # the uses bar turns amber when an active coupon has used 80% of its limit
        "uses_hot": status == "active" and bool(c.max_uses) and c.uses_count * 5 >= c.max_uses * 4,
        # "Copy code" only where the viewer may read the code (a personal one is masked for staff)
        "copy_code": c.code if owner or not c.personal else "",
        "personal": c.personal,
        "url": reverse("portal:coupon_detail", kwargs=kwargs),
        "edit_url": reverse("portal:coupon_edit", kwargs=kwargs),
        "duplicate_url": reverse("portal:coupon_new") + f"?from={c.pk}",
        "pause_url": reverse("portal:coupon_pause", kwargs=kwargs),
        "resume_url": reverse("portal:coupon_resume", kwargs=kwargs),
        "end_url": reverse("portal:coupon_end", kwargs=kwargs),
        "can_pause": owner and c.status == CouponStatus.ACTIVE and status != "expired",
        "can_resume": owner and c.status == CouponStatus.PAUSED,
        "can_end": owner and status == "active",
    }


@require_role(*PORTAL_ROLES)
@require_GET
def coupons_list(request: HttpRequest) -> HttpResponse:
    user = present.current_user(request)
    owner = present.is_owner(request)
    query = ListQuery.from_get(request.GET)
    now = timezone.now()
    page, per_page = paginate(
        user, sel.coupon_list(q=query.q, status=query.status, now=now), "coupons", query.page
    )
    list_url = reverse("portal:coupons")
    counts = sel.coupon_status_counts(q=query.q, now=now)

    def link(number: int | None) -> str:
        return query.url(list_url, page=str(number) if number else None)

    context: dict[str, Any] = {
        "rows": [_row(c, now, owner) for c in page.object_list],
        "page": page,
        "pager": numbered_pager(
            page, link, key="coupons", per_page=per_page, next_url=query.url(list_url)
        ),
        "per_page_url": reverse("portal:coupons_per_page_pref"),
        "query": query,
        "list_url": list_url,
        "is_owner": owner,
        "new_url": reverse("portal:coupon_new"),
        "cards": [
            {
                "key": key or "all",
                "label": label,
                "icon": STATUS_ICONS[key],
                "count": counts.get(key, 0),
                "url": query.url(list_url, status=key),
                "on": query.status == key,
            }
            for key, label in STATUS_CHIPS
        ],
        "given": sel.discount_given_total(),
    }
    response = render(request, "portal/coupons/list.html", context)
    patch_vary_headers(response, ("HX-Request",))
    return protect(response)


@require_role(*PORTAL_ROLES)
@require_POST
def coupons_per_page_pref(request: HttpRequest) -> HttpResponse:
    """Remember the rows per page of the coupon list; back to the list (page 1)."""
    try:
        portal_services.set_preference(
            present.current_user(request), "coupons.per_page", request.POST.get("per_page", "")
        )
    except InvalidPreferenceError:
        return HttpResponseBadRequest("Unknown page size.")
    return see_other(safe_next(request, reverse("portal:coupons")))


# --- the read-only detail -----------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_GET
def coupon_detail(request: HttpRequest, coupon_id: int) -> HttpResponse:
    """Owner and staff. Staff see the number of recipients, never their emails (K25)."""
    owner = present.is_owner(request)
    detail = sel.coupon_detail(coupon_id, include_emails=owner)
    if detail is None:
        raise Http404("No such coupon")
    c = detail.coupon
    categories = {x.id: x.label for x in sel.category_choices()}
    context: dict[str, Any] = {
        "c": c,
        "d": detail,
        "code_shown": sel.code_for_viewer(c.code, personal=c.personal, owner=owner),
        "copy_code": c.code if owner or not c.personal else "",
        "kind_text": texts.kind_text(c.kind, c.value, c.max_discount),
        "status_label": texts.STATUS_LABELS[detail.status],
        "status_class": texts.STATUS_CLASS[detail.status],
        "status": detail.status,
        "kind_icon": KIND_ICONS.get(CouponKind(c.kind), "ticket"),
        "clock": _clock(c, timezone.now()),
        "applies_label": texts.APPLIES_LABELS.get(c.applies_to, c.applies_to),
        "include_categories": [categories.get(i, f"#{i}") for i in detail.include_categories],
        "exclude_categories": [categories.get(i, f"#{i}") for i in detail.exclude_categories],
        "include_products": product_labels(list(detail.include_products)),
        "exclude_products": product_labels(list(detail.exclude_products)),
        "is_owner": owner,
        "list_url": reverse("portal:coupons"),
        "edit_url": reverse("portal:coupon_edit", kwargs={"coupon_id": c.pk}),
        "duplicate_url": reverse("portal:coupon_new") + f"?from={c.pk}",
    }
    return protect(render(request, "portal/coupons/detail.html", context), form=False)


# --- New / Edit (owner, password) ---------------------------------------------------------------
def _initial(detail: sel.CouponDetail, *, duplicate: bool) -> dict[str, Any]:
    """The form's first values from a coupon (Edit), or a Duplicate: empty code, Paused."""
    c = detail.coupon
    return {
        "code": "" if duplicate else c.code,
        "name": c.name,
        "text_it": c.text_it,
        "text_en": c.text_en,
        "status": CouponStatus.PAUSED if duplicate else c.status,
        "kind": c.kind,
        "value": c.value if c.kind != CouponKind.FREE_SHIPPING else None,
        "max_discount": c.max_discount,
        "starts_at": None if duplicate else c.starts_at,
        "ends_at": None if duplicate else c.ends_at,
        "min_subtotal": c.min_subtotal,
        "applies_to": c.applies_to,
        "include_categories": list(detail.include_categories),
        "include_products": list(detail.include_products),
        "exclude_categories": list(detail.exclude_categories),
        "exclude_products": list(detail.exclude_products),
        "max_uses": c.max_uses,
        "max_uses_per_customer": c.max_uses_per_customer,
        "personal": c.personal,
        "recipients": "\n".join(detail.recipient_emails),
        "loaded_at": "" if duplicate else detail.loaded_at,
    }


def _input_of(detail: sel.CouponDetail) -> CouponInput:
    """The coupon as a service input (the first preview of the Edit page)."""
    c = detail.coupon
    return CouponInput(
        code=c.code,
        name=c.name,
        kind=c.kind,
        value=c.value,
        text_it=c.text_it,
        text_en=c.text_en,
        status=c.status,
        max_discount=c.max_discount,
        starts_at=c.starts_at,
        ends_at=c.ends_at,
        min_subtotal=c.min_subtotal,
        applies_to=c.applies_to,
        include_categories=detail.include_categories,
        include_products=detail.include_products,
        exclude_categories=detail.exclude_categories,
        exclude_products=detail.exclude_products,
        max_uses=c.max_uses,
        max_uses_per_customer=c.max_uses_per_customer,
    )


NEW_INITIAL: dict[str, Any] = {
    "status": CouponStatus.ACTIVE,
    "kind": CouponKind.PERCENT,
    "applies_to": AppliesTo.ALL,
    "max_uses_per_customer": 1,
}


def _form_page(
    request: HttpRequest,
    form: CouponForm,
    detail: sel.CouponDetail | None,
    *,
    status: int = 200,
    banner: str = "",
    stale: bool = False,
    preview_data: CouponInput | None = None,
) -> HttpResponse:
    coupon_id = detail.coupon.pk if detail is not None else None
    locked = detail.locked_fields if detail is not None else ()
    subtotal = sample_subtotal(request.POST.get("sample_subtotal"))
    data = preview_data or (form.to_input() if form.is_bound and form.is_valid() else None)
    context: dict[str, Any] = {
        "form": form,
        "is_new": coupon_id is None,
        "d": detail,
        "locked": locked,
        "locked_values": _locked_pairs(detail) if detail is not None else [],
        "banner": banner,
        "stale": stale,
        "issued": formage.issue(FORM_SCOPE, str(coupon_id or "new")),
        "action": (
            reverse("portal:coupon_edit", kwargs={"coupon_id": coupon_id})
            if coupon_id
            else reverse("portal:coupon_new")
        ),
        "back_url": reverse("portal:coupons"),
        "categories": sel.category_choices(),
        "picked": {name: form.ids(name) for name in ("include_categories", "exclude_categories")},
        "include_products": product_labels(form.ids("include_products")),
        "exclude_products": product_labels(form.ids("exclude_products")),
        "kinds": list(texts.KIND_LABELS.items()),
        "applies": list(texts.APPLIES_LABELS.items()),
        "statuses": [(CouponStatus.ACTIVE, _("Active")), (CouponStatus.PAUSED, _("Paused"))],
        **preview_context(data, subtotal),
    }
    return protect(render(request, "portal/coupons/form.html", context, status=status))


def _same_minute(posted: datetime | None, stored: datetime | None) -> bool:
    if posted is None or stored is None:
        return False
    return posted.replace(second=0, microsecond=0) == stored.replace(second=0, microsecond=0)


def _keep_exact_times(data: CouponInput, coupon: Coupon) -> CouponInput:
    """The date boxes hold whole minutes: a start or end that was not touched keeps its exact
    stored time, so a plain save does not shift it or log a change."""
    return replace(
        data,
        starts_at=coupon.starts_at
        if _same_minute(data.starts_at, coupon.starts_at)
        else data.starts_at,
        ends_at=coupon.ends_at if _same_minute(data.ends_at, coupon.ends_at) else data.ends_at,
    )


def _locked_pairs(detail: sel.CouponDetail) -> list[tuple[str, str]]:
    """The values of the locked fields (K26) as posted text: the page carries them as hidden
    inputs because the visible inputs are disabled (a browser does not post those)."""
    c = detail.coupon
    current = {
        "code": c.code,
        "kind": c.kind,
        "value": f"{c.value:.2f}",
        "max_discount": "" if c.max_discount is None else f"{c.max_discount:.2f}",
    }
    return [(name, current[name]) for name in detail.locked_fields]


def _lock_values(post: Any, detail: sel.CouponDetail, *, force: bool = False) -> Any:
    """Fill a locked field a client did not post from the coupon. A posted value is kept as it
    is (the service refuses a changed one with a 409); `force` (the page shown after that 409)
    puts the stored value back instead, so the rejected one is never shown as the current one."""
    data = post.copy()
    for name, value in _locked_pairs(detail):
        if force or name not in data:
            data[name] = value
    return data


@require_role(Role.OWNER)
@password_first(resume=_issue)
@require_http_methods(["GET", "POST"])
def coupon_new(request: HttpRequest) -> HttpResponse:
    source = request.GET.get("from", "")
    if request.method == "GET":
        origin = (
            sel.coupon_detail(int(source), include_emails=True)
            if source.isascii() and source.isdigit()
            else None
        )
        if origin is not None:
            form = CouponForm(initial=_initial(origin, duplicate=True))
            return _form_page(request, form, None)
        return _form_page(request, CouponForm(initial=NEW_INITIAL), None)
    form = CouponForm(request.POST)
    if not formage.is_fresh(FORM_SCOPE, request.POST.get("issued", ""), "new", request):
        return _form_page(request, form, None, status=422, banner=str(formage.TOO_OLD))
    if not form.is_valid():
        return _form_page(request, form, None, status=422)
    try:
        coupon = svc.create_coupon(actor=present.current_user(request), data=form.to_input())
    except ValidationFailed as exc:
        form.put_errors(exc.errors)
        return _form_page(request, form, None, status=422)
    except MarketingError as exc:
        fail(request, exc)
        return _form_page(request, form, None, status=exc.status)
    messages.success(request, _("Coupon %(code)s created.") % {"code": coupon.code})
    return see_other(reverse("portal:coupons"))


@require_role(Role.OWNER)
@password_first(resume=_issue)
@require_http_methods(["GET", "POST"])
def coupon_edit(request: HttpRequest, coupon_id: int) -> HttpResponse:
    detail = sel.coupon_detail(coupon_id, include_emails=True)
    if detail is None:
        raise Http404("No such coupon")
    if request.method == "GET":
        form = CouponForm(initial=_initial(detail, duplicate=False), locked=detail.locked_fields)
        return _form_page(request, form, detail, preview_data=_input_of(detail))
    form = CouponForm(_lock_values(request.POST, detail), locked=detail.locked_fields)
    if not formage.is_fresh(FORM_SCOPE, request.POST.get("issued", ""), str(coupon_id), request):
        return _form_page(request, form, detail, status=422, banner=str(formage.TOO_OLD))
    if not form.is_valid():
        return _form_page(request, form, detail, status=422)
    loaded_at = form.loaded_at_value()
    if loaded_at is None:
        return _form_page(request, form, detail, status=422, banner=str(formage.TOO_OLD))
    try:
        coupon = svc.update_coupon(
            coupon_id,
            actor=present.current_user(request),
            loaded_at=loaded_at,
            data=_keep_exact_times(form.to_input(), detail.coupon),
        )
    except CouponNotFound:
        raise Http404("No such coupon") from None
    except StaleCoupon as exc:
        return _form_page(
            request, form, detail, status=exc.status, banner=texts.translate(exc.reasons[0]),
            stale=True,
        )  # fmt: skip
    except LockedField as exc:
        form = CouponForm(
            _lock_values(request.POST, detail, force=True), locked=detail.locked_fields
        )
        return _form_page(
            request, form, detail, status=exc.status, banner=texts.translate(exc.reasons[0])
        )
    except ValidationFailed as exc:
        form.put_errors(exc.errors)
        return _form_page(request, form, detail, status=422)
    except MarketingError as exc:
        fail(request, exc)
        return _form_page(request, form, detail, status=exc.status)
    messages.success(request, _("Coupon %(code)s saved.") % {"code": coupon.code})
    return see_other(reverse("portal:coupons"))


# --- Pause, End now (owner, no password) and Resume (owner, password) ---------------------------
def _simple_action(request: HttpRequest, coupon_id: int, run: Any, done: str) -> HttpResponse:
    try:
        run(coupon_id, actor=present.current_user(request))
    except CouponNotFound:
        raise Http404("No such coupon") from None
    except MarketingError as exc:
        fail(request, exc)
    else:
        messages.success(request, done)
    return see_other(safe_next(request, reverse("portal:coupons")))


@require_role(Role.OWNER)
@require_POST
def coupon_pause(request: HttpRequest, coupon_id: int) -> HttpResponse:
    return _simple_action(request, coupon_id, svc.pause, _("Coupon paused."))


@require_role(Role.OWNER)
@require_POST
def coupon_end(request: HttpRequest, coupon_id: int) -> HttpResponse:
    return _simple_action(request, coupon_id, svc.end_now, _("Coupon ended."))


def _resume_page(
    request: HttpRequest, detail: sel.CouponDetail, *, status: int = 200, error: str = ""
) -> HttpResponse:
    c = detail.coupon
    context = {
        "c": c,
        "kind_text": texts.kind_text(c.kind, c.value, c.max_discount),
        "issued": formage.issue(FORM_SCOPE, f"{c.pk}:resume"),
        "error": error,
        "action": reverse("portal:coupon_resume", kwargs={"coupon_id": c.pk}),
        "back_url": reverse("portal:coupons"),
    }
    return protect(render(request, "portal/coupons/resume.html", context, status=status))


@require_role(Role.OWNER)
@reauthentication_required()
@require_http_methods(["GET", "POST"])
def coupon_resume(request: HttpRequest, coupon_id: int) -> HttpResponse:
    detail = sel.coupon_detail(coupon_id)
    if detail is None:
        raise Http404("No such coupon")
    back = reverse("portal:coupons")
    if request.method == "GET":
        return _resume_page(request, detail)
    form = ConfirmForm(request.POST)
    token = form.cleaned_data["issued"] if form.is_valid() else ""
    if not formage.is_fresh(FORM_SCOPE, token, f"{coupon_id}:resume", request):
        return _resume_page(request, detail, status=422, error=str(formage.TOO_OLD))
    try:
        svc.resume(coupon_id, actor=present.current_user(request))
    except CouponNotFound:
        raise Http404("No such coupon") from None
    except MarketingError as exc:
        fail(request, exc)
        return see_other(back)
    messages.success(request, _("Coupon resumed."))
    return see_other(back)
