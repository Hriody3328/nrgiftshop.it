"""Offers: the list, the R18 detail, New / Edit (owner, behind the password), End now and Delete
(plan-010 F10, OF22, OF23, OF28, OF32).

Thin: parse, call the selectors / services, render. Every page is owner only (`require_role` is
outermost: staff get a 403 and never a password prompt). New / Edit also ask
for the password first (`password_first`: only the password is in the dialog) and carry a signed
issue time (`issued`), exactly as the coupon form does; the stale guard (`loaded_at`) is the
service's. The services decide what is allowed."""

from typing import Any

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.marketing import offer_selectors as osel
from apps.marketing import selectors as coupon_sel
from apps.marketing.errors import (
    LockedField,
    MarketingError,
    OfferNotFound,
    StaleOffer,
    ValidationFailed,
)
from apps.marketing.services import offers as svc
from apps.portal import services as portal_services
from apps.portal.dialogs import go_to, in_modal
from apps.portal.orders import formage, present
from apps.portal.orders.views import protect, safe_next, see_other
from apps.portal.password_step import password_first
from apps.portal.services import InvalidPreferenceError
from apps.portal.stock.pager import numbered_pager, paginate

from . import texts
from .forms_offers import (
    MAX_PRODUCTS,
    MAX_VARIANTS_HINT,
    Block,
    ListQuery,
    OfferForm,
    attach_errors,
    blocks_from_detail,
    blocks_from_input,
    blocks_from_post,
    is_digits,
    lines_of,
    over_budget,
    posted_product_ids,
)
from .views import fail
from .views_offer_preview import banner_urls, preview_context

FORM_SCOPE = "offer"
STATUS_LABELS = {
    "active": gettext_lazy("Active"),
    "scheduled": gettext_lazy("Scheduled"),
    "ended": gettext_lazy("Ended"),
}
STATUS_CLASS = {"active": "", "scheduled": "warn", "ended": "off"}
STATUS_ICONS = {"": "percent", "active": "check", "scheduled": "clock", "ended": "history"}
STATUS_CHIPS = (("", gettext_lazy("All")), *STATUS_LABELS.items())


# --- the list -------------------------------------------------------------------------------------
def _time(status: str, o: Any, now: Any) -> tuple[str, bool]:
    """The list's one-line time chip ("2d 13h left", "in 3 weeks", "Ended") and whether an active
    offer ends within a day (the chip turns amber)."""
    if status == "active":
        left = (o.ends_at - now).total_seconds()
        return _("%(t)s left") % {"t": texts.short_span(left)}, left < 86400
    if status == "scheduled":
        return _("in %(t)s") % {"t": texts.short_span((o.starts_at - now).total_seconds())}, False
    return _("Ended"), False


def _thumb(o: Any) -> str:
    """The offer's own banner as the row's picture (the phone one is the smaller file)."""
    image = o.banner_mobile or o.banner_desktop
    return image.url if image else ""


def _row(o: Any, now: Any) -> dict[str, Any]:
    status = osel.display_status(o.starts_at, o.ends_at, now)
    kwargs = {"offer_id": o.pk}
    offer_qty = o.offer_qty_total or 0
    sold = o.sold_total or 0
    sold_pct = min(sold * 100 // offer_qty, 100) if offer_qty else 0
    time_text, time_soon = _time(status, o, now)
    return {
        "id": o.pk,
        "title": o.title_en,
        "slug": o.slug,
        "status": status,
        "status_label": STATUS_LABELS[status],
        "status_class": STATUS_CLASS[status],
        "starts_at": o.starts_at,
        "ends_at": o.ends_at,
        "lines": o.line_count,
        "offer_qty": offer_qty,
        "reserved": o.reserved_total or 0,
        "sold": sold,
        "sold_pct": sold_pct,
        "sold_hot": status == "active" and sold_pct >= 80,
        "time_text": time_text,
        "time_soon": time_soon,
        "thumb": _thumb(o),
        "url": reverse("portal:offer_detail", kwargs=kwargs),
        "edit_url": reverse("portal:offer_edit", kwargs=kwargs),
        "duplicate_url": reverse("portal:offer_new") + f"?from={o.pk}",
        "end_url": reverse("portal:offer_end", kwargs=kwargs),
        "delete_url": reverse("portal:offer_delete", kwargs=kwargs),
        "can_edit": status != "ended",
        "can_end": status == "active",
        "can_delete": status == "scheduled",
    }


@require_role(Role.OWNER)
@require_GET
def offers_list(request: HttpRequest) -> HttpResponse:
    user = present.current_user(request)
    query = ListQuery.from_get(request.GET)
    now = timezone.now()
    page, per_page = paginate(
        user, osel.offer_list(q=query.q, status=query.status, now=now), "offers", query.page
    )
    list_url = reverse("portal:offers")
    counts = osel.offer_status_counts(q=query.q, now=now)

    def link(number: int | None) -> str:
        return query.url(list_url, page=str(number) if number else None)

    context: dict[str, Any] = {
        "rows": [_row(o, now) for o in page.object_list],
        "page": page,
        "pager": numbered_pager(
            page, link, key="offers", per_page=per_page, next_url=query.url(list_url)
        ),
        "per_page_url": reverse("portal:offers_per_page_pref"),
        "query": query,
        "list_url": list_url,
        "new_url": reverse("portal:offer_new"),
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
    }
    response = render(request, "portal/offers/list.html", context)
    patch_vary_headers(response, ("HX-Request",))
    return protect(response)


@require_role(Role.OWNER)
@require_POST
def offers_per_page_pref(request: HttpRequest) -> HttpResponse:
    """Remember the rows per page of the offer list; back to the list (page 1)."""
    try:
        portal_services.set_preference(
            present.current_user(request), "offers.per_page", request.POST.get("per_page", "")
        )
    except InvalidPreferenceError:
        return HttpResponseBadRequest("Unknown page size.")
    return see_other(safe_next(request, reverse("portal:offers")))


# --- the R18 detail -------------------------------------------------------------------------------
def _groups(d: osel.OfferDetail) -> list[dict[str, Any]]:
    """The detail lines grouped by product, with the totals of each product."""
    groups: dict[int, dict[str, Any]] = {}
    for ln in d.lines:
        g = groups.setdefault(
            ln.product_id,
            {"id": ln.product_id, "name": ln.product_name_en or ln.product_name,
             "thumb": ln.thumb_url, "lines": [], "offer_qty": 0,
             "reserved": 0, "sold": 0, "left": 0, "margin": 0},
        )  # fmt: skip
        g["lines"].append(ln)
        for key in ("offer_qty", "reserved", "sold", "left"):
            g[key] += getattr(ln, key)
        g["margin"] += ln.margin or 0
    return list(groups.values())


def _clock(offer: Any, now: Any) -> dict[str, int]:
    """How much of the offer's time has passed, in minutes, for the <progress> bar."""
    total = max(int((offer.ends_at - offer.starts_at).total_seconds() // 60), 1)
    passed = int((now - offer.starts_at).total_seconds() // 60)
    return {"total": total, "passed": min(max(passed, 0), total)}


def _shop_url(slug: str) -> str:
    with translation.override("it"):
        return f"{reverse('storefront:shop')}?offer={slug}"


@require_role(Role.OWNER)
@require_GET
def offer_detail(request: HttpRequest, offer_id: int) -> HttpResponse:
    owner = present.is_owner(request)  # fresh check: the margin is owner-only (OF32, A7)
    d = osel.offer_detail(offer_id, include_margin=owner)
    if d is None:
        raise Http404("No such offer")
    kwargs = {"offer_id": offer_id}
    context: dict[str, Any] = {
        "o": d.offer,
        "d": d,
        "groups": _groups(d),
        "clock": _clock(d.offer, timezone.now()),
        "show_margin": owner,
        "status": d.status,
        "status_label": STATUS_LABELS[d.status],
        "status_class": STATUS_CLASS[d.status],
        "list_url": reverse("portal:offers"),
        "edit_url": reverse("portal:offer_edit", kwargs=kwargs),
        "duplicate_url": reverse("portal:offer_new") + f"?from={offer_id}",
        "end_url": reverse("portal:offer_end", kwargs=kwargs),
        "delete_url": reverse("portal:offer_delete", kwargs=kwargs),
        "shop_url": _shop_url(d.offer.slug) if d.status == "active" else "",
    }
    return protect(render(request, "portal/offers/detail.html", context), form=False)


def _leave(request: HttpRequest, url: str) -> HttpResponse:
    return go_to(url) if in_modal(request) else see_other(url)


# --- New / Edit (owner, password) -----------------------------------------------------------------
def _issue(offer_id: int | None = None) -> str:
    return formage.issue(FORM_SCOPE, str(offer_id or "new"))


def _locked_names(detail: osel.OfferDetail | None) -> tuple[str, ...]:
    """OF22: the start and the slug are locked once the offer has started."""
    if detail is not None and detail.offer.starts_at <= timezone.now():
        return ("starts_at", "slug")
    return ()


def _locked_pairs(detail: osel.OfferDetail | None) -> list[tuple[str, str]]:
    """The values of the locked fields as posted text: the visible inputs are disabled (a browser
    does not post those), so the page carries them as hidden inputs."""
    if detail is None:
        return []
    o = detail.offer
    current = {
        "starts_at": timezone.localtime(o.starts_at).strftime("%Y-%m-%dT%H:%M"),
        "slug": o.slug,
    }
    return [(name, current[name]) for name in _locked_names(detail)]


def _lock_values(post: Any, detail: osel.OfferDetail, *, force: bool = False) -> Any:
    data = post.copy()
    for name, value in _locked_pairs(detail):
        if force or name not in data:
            data[name] = value
    return data


def _initial(detail: osel.OfferDetail) -> dict[str, Any]:
    o = detail.offer
    return {
        "title_it": o.title_it,
        "title_en": o.title_en,
        "subtitle_it": o.subtitle_it,
        "subtitle_en": o.subtitle_en,
        "slug": o.slug,
        "starts_at": o.starts_at,
        "ends_at": o.ends_at,
        "priority": o.priority,
        "max_qty_per_order": o.max_qty_per_order,
        "hide_when_sold_out": o.hide_when_sold_out,
        "loaded_at": detail.loaded_at,
    }


def _form_page(
    request: HttpRequest,
    form: OfferForm,
    blocks: list[Block],
    detail: osel.OfferDetail | None,
    *,
    status: int = 200,
    banner: str = "",
    stale: bool = False,
    line_errors: list[str] | None = None,
) -> HttpResponse:
    offer = detail.offer if detail is not None else None
    offer_id = offer.pk if offer is not None else None
    context: dict[str, Any] = {
        "form": form,
        "blocks": blocks,
        "is_new": offer_id is None,
        "status_label": STATUS_LABELS[detail.status] if detail else "",
        "status_class": STATUS_CLASS[detail.status] if detail else "",
        "o": offer,
        "locked": _locked_names(detail),
        "locked_values": _locked_pairs(detail),
        "banner": banner,
        "stale": stale,
        "line_errors": line_errors or [],
        "bad_lines": any(b.errors or any(r.errors for r in b.rows) for b in blocks),
        "max_products": MAX_PRODUCTS,
        "max_variants": MAX_VARIANTS_HINT,
        "issued": _issue(offer_id),
        "action": (
            reverse("portal:offer_edit", kwargs={"offer_id": offer_id})
            if offer_id
            else reverse("portal:offer_new")
        ),
        "back_url": reverse("portal:offer_detail", kwargs={"offer_id": offer_id})
        if offer_id
        else reverse("portal:offers"),
        "categories": coupon_sel.category_choices(),
        "banner_desktop": offer.banner_desktop.url if offer and offer.banner_desktop else "",
        "banner_mobile": offer.banner_mobile.url if offer and offer.banner_mobile else "",
        **preview_context(form, blocks, banner_urls(offer, form)),
    }
    return protect(render(request, "portal/offers/form.html", context, status=status))


def _too_many(post: Any, blocks: list[Block]) -> list[str]:
    """A form with more products than the cap (counted before any are cut) or more fields than the
    request can carry is refused: never saved shortened (A18)."""
    posted = len(posted_product_ids(post))
    if over_budget(max(posted, len(blocks)), sum(len(b.rows) for b in blocks)):
        return [
            _(
                "This offer is too big for one form: up to %(n)s products and about %(v)s "
                "variants. Remove some products and add them in a second offer."
            )
            % {"n": MAX_PRODUCTS, "v": MAX_VARIANTS_HINT}
        ]
    return []


def _check(post: Any, form: OfferForm, blocks: list[Block]) -> tuple[Any, list[str]] | None:
    """The shape checks of a posted form: the lines when all is readable, else None (the page is
    shown again with the problems next to the fields)."""
    lines, clean = lines_of(blocks)
    many = _too_many(post, blocks)
    if not form.is_valid() or not clean or many:
        return None
    return lines, []


@require_role(Role.OWNER)
@password_first(resume=_issue)
@require_http_methods(["GET", "POST"])
def offer_new(request: HttpRequest) -> HttpResponse:
    if request.method == "GET":
        source = request.GET.get("from", "")
        if is_digits(source):
            try:
                data = svc.duplicate_input(int(source))
            except OfferNotFound:
                raise Http404("No such offer") from None
            initial = {
                "title_it": data.title_it,
                "title_en": data.title_en,
                "subtitle_it": data.subtitle_it,
                "subtitle_en": data.subtitle_en,
                "priority": data.priority,
                "max_qty_per_order": data.max_qty_per_order,
                "hide_when_sold_out": data.hide_when_sold_out,
            }
            return _form_page(
                request, OfferForm(initial=initial), blocks_from_input(data.lines), None
            )
        return _form_page(request, OfferForm(initial={"priority": 0}), [], None)
    form = OfferForm(request.POST, request.FILES)
    blocks = blocks_from_post(request.POST)
    if not formage.is_fresh(FORM_SCOPE, request.POST.get("issued", ""), "new", request):
        return _form_page(request, form, blocks, None, status=422, banner=str(formage.TOO_OLD))
    checked = _check(request.POST, form, blocks)
    if checked is None:
        return _form_page(
            request, form, blocks, None, status=422, line_errors=_too_many(request.POST, blocks)
        )
    try:
        offer = svc.create_offer(
            actor=present.current_user(request), data=form.to_input(checked[0])
        )
    except ValidationFailed as exc:
        form.put_errors(exc.errors)
        return _form_page(
            request, form, blocks, None, status=422, line_errors=attach_errors(blocks, exc.errors)
        )
    except MarketingError as exc:
        fail(request, exc)
        return _form_page(request, form, blocks, None, status=exc.status)
    messages.success(request, _("Offer %(title)s created.") % {"title": offer.title_en})
    return see_other(reverse("portal:offer_detail", kwargs={"offer_id": offer.pk}))


@require_role(Role.OWNER)
@password_first(resume=_issue)
@require_http_methods(["GET", "POST"])
def offer_edit(request: HttpRequest, offer_id: int) -> HttpResponse:
    detail = osel.offer_detail(offer_id)
    if detail is None:
        raise Http404("No such offer")
    back = see_other(reverse("portal:offer_detail", kwargs={"offer_id": offer_id}))
    if detail.status == "ended":  # OF23: an ended offer is read-only (the page has Duplicate)
        messages.info(request, _("An ended offer cannot be edited. Duplicate it instead."))
        return back
    locked = _locked_names(detail)
    if request.method == "GET":
        form = OfferForm(initial=_initial(detail), locked=locked)
        return _form_page(request, form, blocks_from_detail(detail), detail)
    form = OfferForm(_lock_values(request.POST, detail), request.FILES, locked=locked)
    blocks = blocks_from_post(request.POST, detail)
    if not formage.is_fresh(FORM_SCOPE, request.POST.get("issued", ""), str(offer_id), request):
        return _form_page(request, form, blocks, detail, status=422, banner=str(formage.TOO_OLD))
    checked = _check(request.POST, form, blocks)
    if checked is None:
        return _form_page(
            request, form, blocks, detail, status=422, line_errors=_too_many(request.POST, blocks)
        )
    loaded_at = form.loaded_at_value()
    if loaded_at is None:
        return _form_page(request, form, blocks, detail, status=422, banner=str(formage.TOO_OLD))
    try:
        offer = svc.update_offer(
            offer_id,
            actor=present.current_user(request),
            loaded_at=loaded_at,
            data=form.to_input(checked[0]),
        )
    except OfferNotFound:
        raise Http404("No such offer") from None
    except StaleOffer as exc:
        return _form_page(
            request, form, blocks, detail, status=exc.status,
            banner=texts.translate(exc.reasons[0]), stale=True,
        )  # fmt: skip
    except LockedField as exc:
        form = OfferForm(
            _lock_values(request.POST, detail, force=True), request.FILES, locked=locked
        )
        return _form_page(
            request, form, blocks, detail, status=exc.status,
            banner=texts.translate(exc.reasons[0]),
        )  # fmt: skip
    except ValidationFailed as exc:
        form.put_errors(exc.errors)
        return _form_page(
            request, form, blocks, detail, status=422,
            line_errors=attach_errors(blocks, exc.errors),
        )  # fmt: skip
    except MarketingError as exc:
        fail(request, exc)
        if exc.status == 409:  # e.g. the offer ended while the form was open
            return back
        return _form_page(request, form, blocks, detail, status=exc.status)
    messages.success(request, _("Offer %(title)s saved.") % {"title": offer.title_en})
    return see_other(reverse("portal:offer_detail", kwargs={"offer_id": offer.pk}))


# --- End now and Delete (owner, no password) ------------------------------------------------------
END_PAGE = "portal/offers/end.html"


def _confirm_page(request: HttpRequest, template: str, offer_id: int) -> HttpResponse:
    d = osel.offer_detail(offer_id)
    if d is None:
        raise Http404("No such offer")
    context = {
        "o": d.offer,
        "d": d,
        "status": d.status,
        "status_label": STATUS_LABELS[d.status],
        "status_class": STATUS_CLASS[d.status],
        "action": request.path,
        "back_url": reverse("portal:offer_detail", kwargs={"offer_id": offer_id}),
        "issued": formage.issue(FORM_SCOPE, f"{offer_id}:{template}"),
        "ending": template == END_PAGE,
    }
    if in_modal(request):
        template = "portal/offers/_confirm_modal.html"
    return protect(render(request, template, context))


def _run(request: HttpRequest, offer_id: int, run: Any, done: str, *, then: str) -> HttpResponse:
    detail_url = reverse("portal:offer_detail", kwargs={"offer_id": offer_id})
    try:
        run(offer_id, actor=present.current_user(request))
    except OfferNotFound:
        raise Http404("No such offer") from None
    except MarketingError as exc:
        fail(request, exc)
        return _leave(request, detail_url)
    messages.success(request, done)
    return _leave(request, then or detail_url)


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def offer_end(request: HttpRequest, offer_id: int) -> HttpResponse:
    """GET: the confirm page (what stops, what stays). POST: End now (OF23)."""
    if request.method == "GET":
        return _confirm_page(request, END_PAGE, offer_id)
    return _run(request, offer_id, svc.end_now, _("Offer ended."), then="")


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def offer_delete(request: HttpRequest, offer_id: int) -> HttpResponse:
    """GET: the confirm page. POST: delete a Scheduled offer that has no orders (OF23)."""
    if request.method == "GET":
        return _confirm_page(request, "portal/offers/delete.html", offer_id)
    return _run(
        request, offer_id, svc.delete_offer, _("Offer deleted."), then=reverse("portal:offers")
    )
