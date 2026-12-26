"""Publish, End now, Unpublish, Delete and Duplicate (plan-009 slice A, owner only). GET shows the
confirm page; POST calls the service and answers 303."""

from collections.abc import Callable
from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.content import selectors
from apps.content.banner_models import Banner
from apps.content.errors import BannerError, BannerInvalid, BannerStateError, StaleBanner
from apps.content.services import banners as svc
from apps.portal.orders import present
from apps.portal.orders.views import protect, see_other

from .forms_banners import parse_stamp
from .views_banner_preview import preview_context
from .views_banners import ACTIONS, STATUSES, banner_or_404, edit_url, fail, status_of

# action: (question, button, button class)
_CONFIRM = {
    "publish": ("Publish this banner?", "Publish", "btn-primary"),
    "end": ("End this banner now?", "End now", "btn-danger"),
    "unpublish": ("Move this banner back to Draft?", "Unpublish", "btn-primary"),
    "delete": ("Delete this banner?", "Delete", "btn-danger"),
}


def _confirm_page(
    request: HttpRequest,
    banner: Banner,
    kind: str,
    *,
    status: int = 200,
    errors: list[str] | None = None,
) -> HttpResponse:
    now = timezone.now()
    live = selectors.live_banners(now)
    shown = status_of(banner, now, {b.pk for b in live.values()})
    label, pill = STATUSES[shown]
    question, button, button_class = _CONFIRM[kind]
    context: dict[str, Any] = {
        "o": banner,
        "kind": kind,
        "question": question,
        "button": button,
        "button_class": button_class,
        "banner_status": shown,
        "status_label": label,
        "pill": pill,
        "errors": errors or [],
        "action": reverse(f"portal:banner_{kind}", kwargs={"banner_id": banner.pk}),
        "back_url": edit_url(banner.pk),
        "loaded_at": banner.updated_at.isoformat(),
    }
    if kind == "publish":
        other = live.get(banner.slot)
        context["replaces"] = other.name if other else "Built-in default"
        context["starts_later"] = bool(banner.starts_at and banner.starts_at > now)
        context.update(preview_context(request, banner, lang_switch=False))
    return protect(render(request, "portal/banners/confirm.html", context, status=status))


def _refuse_state(request: HttpRequest, banner: Banner, kind: str) -> HttpResponse | None:
    """A confirm page of an action the banner's status does not allow goes back to the editor."""
    if kind in ACTIONS[status_of(banner, timezone.now())]:
        return None
    messages.error(request, BannerStateError.message)
    return see_other(edit_url(banner.pk))


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def banner_publish(request: HttpRequest, banner_id: int) -> HttpResponse:
    banner = banner_or_404(banner_id)
    if request.method == "GET":
        return _refuse_state(request, banner, "publish") or _confirm_page(
            request, banner, "publish"
        )
    loaded_at = parse_stamp(request.POST.get("loaded_at", ""))
    try:
        if loaded_at is None:
            raise StaleBanner()
        svc.publish_banner(banner_id, actor=present.current_user(request), loaded_at=loaded_at)
    except BannerInvalid as exc:
        lines = [m for found in exc.errors.values() for m in found]
        return _confirm_page(request, banner_or_404(banner_id), "publish", status=422, errors=lines)
    except (StaleBanner, BannerStateError) as exc:
        return _confirm_page(
            request, banner_or_404(banner_id), "publish", status=409, errors=[exc.message]
        )
    except BannerError as exc:
        fail(request, exc)
        return see_other(edit_url(banner_id))
    messages.success(request, f"Banner {banner.name} published.")
    return see_other(edit_url(banner_id))


def _run(
    request: HttpRequest, banner_id: int, run: Callable[..., Any], done: str, *, then: str = ""
) -> HttpResponse:
    try:
        run(banner_id, actor=present.current_user(request))
    except BannerError as exc:
        fail(request, exc)
        return see_other(edit_url(banner_id))
    messages.success(request, done)
    return see_other(then or edit_url(banner_id))


def _action(
    request: HttpRequest,
    banner_id: int,
    kind: str,
    run: Callable[..., Any],
    done: str,
    *,
    then: str = "",
) -> HttpResponse:
    if request.method == "GET":
        banner = banner_or_404(banner_id)
        return _refuse_state(request, banner, kind) or _confirm_page(request, banner, kind)
    return _run(request, banner_id, run, done, then=then)


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def banner_end(request: HttpRequest, banner_id: int) -> HttpResponse:
    return _action(request, banner_id, "end", svc.end_banner, "Banner ended.")


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def banner_unpublish(request: HttpRequest, banner_id: int) -> HttpResponse:
    return _action(
        request, banner_id, "unpublish", svc.unpublish_banner, "Banner is a draft again."
    )


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def banner_delete(request: HttpRequest, banner_id: int) -> HttpResponse:
    return _action(
        request, banner_id, "delete", svc.delete_banner, "Banner deleted.",
        then=reverse("portal:banners"),
    )  # fmt: skip


@require_role(Role.OWNER)
@require_POST
def banner_duplicate(request: HttpRequest, banner_id: int) -> HttpResponse:
    try:
        copy = svc.duplicate_banner(banner_id, actor=present.current_user(request))
    except BannerError as exc:
        fail(request, exc)
        return see_other(edit_url(banner_id))
    messages.success(request, f"{copy.name} created as a draft.")
    return see_other(edit_url(copy.pk))
