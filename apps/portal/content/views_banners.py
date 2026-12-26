"""Home & banners: the list, New (slot picker + form) and Edit (plan-009 slice A, owner only).

Thin: parse, call `apps.content` selectors / services, render. The services decide what is allowed
and re-check the owner inside their transaction."""

from collections.abc import Collection
from datetime import datetime
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.content import banner_rules, presenter, selectors
from apps.content.banner_models import Banner, Slot
from apps.content.errors import (
    BannerError,
    BannerInvalid,
    BannerNotFound,
    BannerStateError,
    NotOwner,
    StaleBanner,
)
from apps.content.services import banners as svc
from apps.portal.orders import present
from apps.portal.orders.views import protect, see_other
from apps.portal.stock.forms import clean_q
from apps.portal.stock.pager import numbered_pager, query_string
from apps.portal.stock.views_purchases import _with_query

from .forms_banners import BannerForm, initial_of, parse_stamp
from .views_banner_preview import posted_lang, preview_context, unsaved_banner

PAGE_SIZE = 50
# (label, pill class) per derived status
STATUSES = {
    "draft": ("Draft", " off"),
    "scheduled": ("Scheduled", " warn"),
    "live": ("Live", ""),
    "waiting": ("Waiting", " warn"),
    "ended": ("Ended", " off"),
}
# the list's filter cards: (status, label, icon); "" is All
CHIPS = (
    ("", "All", "image"),
    ("live", "Live", "check"),
    ("scheduled", "Scheduled", "clock"),
    ("draft", "Drafts", "pencil"),
    ("ended", "Ended", "history"),
)
ACTIONS = {
    "draft": ("publish", "duplicate", "delete"),
    "scheduled": ("unpublish", "duplicate"),
    "live": ("end", "duplicate"),
    "waiting": ("end", "duplicate"),
    "ended": ("duplicate", "delete"),
}


# --- shared by the three view modules -------------------------------------------------------------
def banner_or_404(banner_id: int) -> Banner:
    try:
        return selectors.get_banner(banner_id)
    except BannerNotFound:
        raise Http404("No such banner") from None


def fail(request: HttpRequest, exc: BannerError) -> None:
    """A service refusal as a message. A missing banner is a 404, a permission error a 403."""
    if isinstance(exc, BannerNotFound):
        raise Http404("No such banner")
    if isinstance(exc, NotOwner):
        raise PermissionDenied
    messages.error(request, exc.message)


def status_of(banner: Banner, now: datetime, live_ids: Collection[int] | None = None) -> str:
    if live_ids is None:
        live_ids = {b.pk for b in selectors.live_banners(now).values()}
    return banner_rules.display_status(banner, now, live_ids)


def thumb_of(banner: Banner) -> str:
    if banner.image_small:
        return str(banner.image_small.url)
    if banner.image:
        return str(banner.image.url)
    return default_picture(banner.slot)


def default_picture(slot: str) -> str:
    """The smallest built-in image of the slot (cards and list thumbs)."""
    picture = presenter.default_view(slot, "en").picture
    return picture.phone_src or picture.src


def edit_url(banner_id: int) -> str:
    return reverse("portal:banner_edit", kwargs={"banner_id": banner_id})


def _row(banner: Banner, now: datetime, live_ids: Collection[int]) -> dict[str, Any]:
    status = banner_rules.display_status(banner, now, live_ids)
    label, pill = STATUSES[status]
    return {
        "b": banner,
        "status": status,
        "status_label": label,
        "pill": pill,
        "slot_label": banner.get_slot_display(),
        "thumb": thumb_of(banner),
        "url": edit_url(banner.pk),
    }


def _now_cards(live: dict[str, Banner]) -> list[dict[str, Any]]:
    """The strip "On the home page now": what each slot shows."""
    new_url = reverse("portal:banner_new")
    cards = []
    for slot in Slot:
        banner = live.get(slot.value)
        cards.append(
            {
                "slot": slot.value,
                "label": slot.label,
                "banner": banner,
                "thumb": thumb_of(banner) if banner else default_picture(slot.value),
                "url": edit_url(banner.pk) if banner else f"{new_url}?slot={slot.value}",
            }
        )
    return cards


# --- list -----------------------------------------------------------------------------------------
@require_role(Role.OWNER)
@require_GET
def banner_list_page(request: HttpRequest) -> HttpResponse:
    q = clean_q(request.GET.get("q"), limit=selectors.MAX_SEARCH)
    status = request.GET.get("status", "")
    if status not in {key for key, _label, _icon in CHIPS}:
        status = ""
    slot = request.GET.get("slot", "")
    if slot not in Slot.values:
        slot = ""
    now = timezone.now()
    live = selectors.live_banners(now)
    live_ids = {b.pk for b in live.values()}
    counts = selectors.banner_counts(q, slot, now, live_ids)
    page = Paginator(selectors.banner_list(q, status, slot, now), PAGE_SIZE).get_page(
        request.GET.get("page")
    )
    list_url = reverse("portal:banners")
    base = {"q": q, "status": status, "slot": slot}

    def link(number: int | None) -> str:
        return _with_query(list_url, query_string(base, page=number))

    context: dict[str, Any] = {
        "rows": [_row(b, now, live_ids) for b in page.object_list],
        "page": page,
        "pager": numbered_pager(
            page,
            link,
            key="",
            per_page=PAGE_SIZE,
            next_url=_with_query(list_url, query_string(base)),
        ),
        "chips": [
            {
                "key": value or "all",
                "label": label,
                "icon": icon,
                "count": counts[value or "all"],
                "url": _with_query(list_url, query_string(base, status=value)),
                "on": status == value,
            }
            for value, label, icon in CHIPS
        ],
        "now_cards": _now_cards(live),
        "q": q,
        "status": status,
        "slot": slot,
        "slots": Slot.choices,
        "has_filters": bool(q or status or slot),
        "list_url": list_url,
    }
    response = render(request, "portal/banners/list.html", context)
    patch_vary_headers(response, ("HX-Request",))
    return protect(response)


# --- New / Edit -----------------------------------------------------------------------------------
def _form_page(
    request: HttpRequest,
    form: BannerForm,
    slot: str,
    banner: Banner | None,
    *,
    status: int = 200,
    alert: str = "",
    stale: bool = False,
) -> HttpResponse:
    now = timezone.now()
    shown = status_of(banner, now) if banner else "draft"
    label, pill = STATUSES[shown]
    spec = banner_rules.IMAGE_SPECS[slot]
    published = banner is not None and banner.status == "published"
    started = bool(published and banner and banner.starts_at and banner.starts_at <= now)
    if started and banner:
        # a disabled field shows its initial value, which a bound form does not have
        form.initial["starts_at"] = banner.starts_at
        form.fields["starts_at"].disabled = True
        form.fields["starts_at"].help_text = "This banner has started: its start is locked."
    if request.method == "POST":
        # a refused save shows what was typed (the chosen files are not kept)
        preview = preview_context(
            request, unsaved_banner(request, banner), lang=posted_lang(request)
        )
    else:
        preview = preview_context(request, banner or Banner(slot=slot))
    context: dict[str, Any] = {
        "form": form,
        "max_bytes": settings.PRODUCT_IMAGE_MAX_BYTES,
        "o": banner,
        "slot": slot,
        "slot_label": Slot(slot).label,
        "is_hero": slot == Slot.HERO,
        "status": shown,
        "status_label": label,
        "pill": pill,
        "actions": ACTIONS[shown] if banner else (),
        "published": published,
        "readonly": shown == "ended",
        "alert": alert,
        "stale": stale,
        "choose_again": status != 200 and bool(request.FILES),
        "action": edit_url(banner.pk) if banner else reverse("portal:banner_new"),
        "back_url": reverse("portal:banners"),
        "thumb": thumb_of(banner) if banner and banner.image else "",
        "phone_thumb": banner.image_mobile.url if banner and banner.image_mobile else "",
        "spec": spec[banner_rules.MAIN],
        "phone_spec": spec[banner_rules.PHONE],
        **preview,
    }
    return protect(render(request, "portal/banners/form.html", context, status=status))


def _slot_picker(request: HttpRequest) -> HttpResponse:
    live = selectors.live_banners(timezone.now())
    return protect(
        render(request, "portal/banners/slot_pick.html", {"cards": _now_cards(live)}), form=False
    )


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def banner_new(request: HttpRequest) -> HttpResponse:
    slot = (request.POST if request.method == "POST" else request.GET).get("slot", "")
    if slot not in Slot.values:
        return _slot_picker(request)
    if request.method == "GET":
        today = timezone.localdate()
        initial = {
            "name": f"{Slot(slot).label} – {today.day} {today:%b}",  # noqa: RUF001
            "position": "left",
            "tone": "light",
            "focus": "mc",
        }
        return _form_page(request, BannerForm(initial=initial), slot, None)
    form = BannerForm(request.POST, request.FILES)
    if not form.is_valid():
        return _form_page(request, form, slot, None, status=422)
    try:
        banner = svc.create_banner(actor=present.current_user(request), data=form.to_input(slot))
    except BannerInvalid as exc:
        form.put_errors(exc.errors)
        return _form_page(request, form, slot, None, status=422)
    except BannerError as exc:
        fail(request, exc)
        return _form_page(request, form, slot, None, status=exc.status)
    messages.success(request, f"Draft {banner.name} saved.")
    if request.POST.get("intent") == "publish":
        return see_other(reverse("portal:banner_publish", kwargs={"banner_id": banner.pk}))
    return see_other(edit_url(banner.pk))


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def banner_edit(request: HttpRequest, banner_id: int) -> HttpResponse:
    banner = banner_or_404(banner_id)
    ended = status_of(banner, timezone.now(), ()) == "ended"
    if request.method == "GET":
        form = BannerForm(initial=initial_of(banner), banner=banner)
        return _form_page(request, form, banner.slot, banner)
    if ended:
        messages.error(request, "An ended banner cannot be edited. Duplicate it instead.")
        return see_other(edit_url(banner_id))
    form = BannerForm(request.POST, request.FILES, banner=banner)
    if not form.is_valid():
        return _form_page(request, form, banner.slot, banner, status=422)
    loaded_at = parse_stamp(form.cleaned_data["loaded_at"])
    try:
        if loaded_at is None:
            raise StaleBanner()
        saved = svc.update_banner(
            banner_id,
            actor=present.current_user(request),
            loaded_at=loaded_at,
            data=form.to_input(banner.slot),
        )
    except BannerInvalid as exc:
        form.put_errors(exc.errors)
        # the service changed nothing: show the page with the stored row
        return _form_page(request, form, banner.slot, banner_or_404(banner_id), status=422)
    except (StaleBanner, BannerStateError) as exc:
        current = banner_or_404(banner_id)
        if status_of(current, timezone.now(), ()) == "ended":
            fail(request, exc)
            return see_other(edit_url(banner_id))
        return _form_page(
            request, form, current.slot, current, status=exc.status,
            alert=exc.message, stale=True,
        )  # fmt: skip
    except BannerError as exc:
        fail(request, exc)
        return _form_page(request, form, banner.slot, banner, status=exc.status)
    if request.POST.get("intent") == "publish" and saved.status == "draft":
        return see_other(reverse("portal:banner_publish", kwargs={"banner_id": banner_id}))
    messages.success(request, f"Banner {saved.name} saved.")
    return see_other(edit_url(banner_id))
