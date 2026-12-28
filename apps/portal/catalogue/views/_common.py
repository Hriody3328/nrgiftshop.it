"""Shared by the product views: error -> status mapping, fragment panels, same-site `next`."""

from typing import Any, cast

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

from apps.accounts.models import Role, User
from apps.catalogue import selectors
from apps.catalogue.errors import (
    CatalogueError,
    ImageRejectedError,
    PermissionDeniedError,
    TooManyIdsError,
    ValidationFailed,
)
from apps.catalogue.models import Product
from apps.catalogue.services import products as product_services

PANELS = ("images", "variants", "status")


def current_user(request: HttpRequest) -> User:
    return cast(User, request.user)


def is_owner(request: HttpRequest) -> bool:
    return current_user(request).role == Role.OWNER


def is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def status_for(exc: CatalogueError) -> int:
    """The HTTP status of a domain error (API contract)."""
    if isinstance(exc, PermissionDeniedError):
        return 403
    if isinstance(exc, ValidationFailed | ImageRejectedError):
        return 422
    if isinstance(exc, TooManyIdsError):
        return 400
    return 409


def error_lines(exc: CatalogueError) -> list[str]:
    """Short sentences for a banner. Field errors of a ValidationFailed are flattened."""
    if isinstance(exc, ValidationFailed) and exc.errors:
        return [_(m) for messages_ in exc.errors.values() for m in messages_]
    return [_(r) for r in exc.reasons] or [_(str(exc)) if str(exc) else _("Something went wrong.")]


def deny_if_forbidden(exc: CatalogueError) -> None:
    """A role error is a 403 page everywhere, never a banner."""
    if isinstance(exc, PermissionDeniedError):
        raise PermissionDenied


def safe_next(request: HttpRequest, fallback: str) -> str:
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return fallback


def product_or_404(product_id: int) -> Product:
    return get_object_or_404(Product, pk=product_id)


def edit_url(product_id: int, anchor: str = "") -> str:
    url = reverse("portal:product_edit", kwargs={"product_id": product_id})
    return f"{url}#{anchor}" if anchor else url


def detail_or_404(product_id: int) -> Product:
    """The product with everything the edit page shows (see `selectors.product_detail`)."""
    product = selectors.product_detail(product_id)
    if product is None:
        raise Http404
    return product


def panel_context(request: HttpRequest, product_id: int) -> dict[str, Any]:
    product = detail_or_404(product_id)
    return {
        "product": product,
        "is_owner": is_owner(request),
        "problems": [_(p) for p in product_services.activation_problems(product)],
        "max_images": int(settings.PRODUCT_IMAGES_MAX),
        "missing_variants": selectors.missing_variant_count(product),
    }


def respond_panel(
    request: HttpRequest,
    product_id: int,
    panel: str,
    *,
    exc: CatalogueError | None = None,
    success: str = "",
    extra: dict[str, Any] | None = None,
) -> HttpResponse:
    """Result of a fragment action. HTMX gets the re-rendered panel (409 / 422 included, with the
    error banner); a plain form post gets a flash message and a redirect to the edit page."""
    if exc is not None:
        deny_if_forbidden(exc)
    if is_htmx(request):
        context = {**panel_context(request, product_id), **(extra or {})}
        context["error_lines"] = error_lines(exc) if exc else []
        # images / variants panels also refresh the header's Online switch (what still blocks it)
        context["panel_response"] = True
        # Refresh the page's `loaded_at` only if the page was current before this action.
        context["oob"] = getattr(request, "page_in_sync", True)
        status = status_for(exc) if exc else 200
        return render(request, f"portal/products/panels/{panel}.html", context, status=status)
    if exc is not None:
        for line in error_lines(exc):
            messages.error(request, line)
    elif success:
        messages.success(request, success)
    return redirect(edit_url(product_id, f"panel-{panel}"))
