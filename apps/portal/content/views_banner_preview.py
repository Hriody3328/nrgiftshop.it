"""The live preview of the banner editor (plan-009 AC3). The POST leaves out the file inputs and
writes nothing: it builds an unsaved `Banner` and renders the storefront's own partials into an
iframe document, so the preview cannot drift from the shop. A chosen, unsaved image is put into the
frame by `portal/banners.js`; the server only learns its size."""

import re
from datetime import datetime
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue.public_selectors import public_terms
from apps.content import banner_rules, presenter, selectors
from apps.content.banner_models import Banner, Focus, LinkKind, Position, Slot, Tone
from apps.content.errors import BannerNotFound
from apps.marketing import offer_selectors as osel
from apps.portal.orders.views import protect

from .forms_banners import PREFIXES, TEXT_FIELDS, link_ref, max_length

_SIZE = re.compile(r"([0-9]{1,6})x([0-9]{1,6})")
_ID = re.compile(r"[0-9]{1,17}")


def _size(raw: str) -> tuple[int, int] | None:
    match = _SIZE.fullmatch(raw)
    if match is None or not int(match[1]) or not int(match[2]):
        return None
    return int(match[1]), int(match[2])


def _frame(request: HttpRequest, banner: Banner, lang: str, now: datetime) -> str:
    """The iframe document: the edited banner in the storefront partials of its slot."""
    categories = public_terms("category")
    gift = banner_rules.gift_box(categories)
    # the hero partial shows no other slot; the promos frame shows both
    live = {} if banner.slot == Slot.HERO else selectors.live_banners(now)
    views = presenter.preview_views(
        banner, lang, live, gift.slug if gift else "", {t.slug for t in categories}
    )
    context: dict[str, Any] = {
        "pv_lang": lang,
        "slot": banner.slot,
        "view": views.hero,
        "a": views.promo_a,
        "b": views.promo_b,
    }
    return render_to_string("portal/banners/_frame.html", context, request=request)


def preview_context(
    request: HttpRequest,
    banner: Banner,
    *,
    lang: str = "it",
    lang_switch: bool = True,
    **pending: Any,
) -> dict[str, Any]:
    """The context of `_preview.html` for a saved or unsaved banner."""
    now = timezone.now()
    offer_running = banner.slot == Slot.HERO and bool(osel.active_offers(now))
    errors, warnings = banner_rules.image_warnings(banner, forced_left=offer_running, **pending)
    return {
        "pv": {
            "doc": _frame(request, banner, lang, now),
            "lang": lang,
            "lang_switch": lang_switch,
            "slot": banner.slot,
            "own_phone": bool(banner.image_mobile),
            "errors": errors,
            "warnings": warnings,
            "pending": pending.get("pending") or pending.get("pending_phone"),
            "offer_running": offer_running,
        }
    }


def _saved(raw: str) -> Banner | None:
    if not _ID.fullmatch(raw):
        return None
    try:
        return selectors.get_banner(int(raw))
    except BannerNotFound:
        return None


def unsaved_banner(request: HttpRequest, saved: Banner | None) -> Banner:
    """The posted values as a `Banner` that is never saved. Junk is dropped, not reported."""
    post = request.POST
    slot = saved.slot if saved else post.get("slot", "")
    if slot not in Slot.values:
        slot = Slot.HERO
    values: dict[str, Any] = {
        name: post.get(name, "").replace("\x00", "").strip()[: max_length(name)]
        for name in TEXT_FIELDS
    }
    for prefix in PREFIXES:
        kind = post.get(f"{prefix}_kind", "")
        kind = kind if kind in LinkKind.values else ""
        values[f"{prefix}_kind"] = kind
        values[f"{prefix}_ref"] = link_ref(post, prefix).replace("\x00", "").strip()[:200]
    for name, choices, default in (
        ("position", Position, Position.LEFT),
        ("tone", Tone, Tone.LIGHT),
        ("focus", Focus, Focus.MIDDLE_CENTER),
    ):
        value = post.get(name, "")
        values[name] = value if value in choices.values else default
    banner = Banner(slot=slot, **values)
    if saved is not None:
        for field in ("image", "image_small", "image_w", "image_h", "image_luma"):
            setattr(banner, field, getattr(saved, field))
        if not post.get("remove_image_mobile"):
            for field in ("image_mobile", "mobile_w", "mobile_h", "mobile_luma"):
                setattr(banner, field, getattr(saved, field))
    return banner


def posted_lang(request: HttpRequest) -> str:
    return "en" if request.POST.get("pv_lang") == "en" else "it"


@require_role(Role.OWNER)
@require_POST
def banner_preview(request: HttpRequest) -> HttpResponse:
    """Always 200. Writes nothing."""
    post = request.POST
    saved = _saved(post.get("banner", ""))
    ended = saved is not None and banner_rules.display_status(saved, timezone.now(), ()) == "ended"
    # an ended banner is read-only: its disabled inputs are not posted, so show what is stored
    banner = saved if ended and saved is not None else unsaved_banner(request, saved)
    context = preview_context(
        request,
        banner,
        lang=posted_lang(request),
        pending=post.get("pending_image") == "1",
        pending_size=_size(post.get("pending_image_size", ""))
        if post.get("pending_image") == "1"
        else None,
        pending_phone=post.get("pending_mobile") == "1",
        pending_phone_size=_size(post.get("pending_mobile_size", ""))
        if post.get("pending_mobile") == "1"
        else None,
    )
    context["oob"] = True  # the warnings go to the page's live region, outside the swapped area
    return protect(render(request, "portal/banners/_preview.html", context))
