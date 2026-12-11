"""Remembers, before a product panel action runs, whether the edit page was still up to date."""

from collections.abc import Callable
from typing import Any

from django.http import HttpRequest, HttpResponse

from apps.catalogue.models import Product

LOADED_AT_HEADER = "X-Loaded-At"


class PageStateMiddleware:
    """An HTMX panel action (photos, options, status) bumps `Product.updated_at`, so the page's
    hidden `loaded_at` is refreshed after it. That refresh is only safe when the page was current
    BEFORE the action: if someone else saved in between, the old `loaded_at` must stay so the
    next Save is refused (409) instead of silently overwriting their changes.

    The page sends its `loaded_at` in `X-Loaded-At` (static/portal/htmx-setup.js). The result is
    `request.page_in_sync`; without the header (plain form posts) it is True, as before.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view: Callable[..., Any],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> None:
        request.page_in_sync = True  # type: ignore[attr-defined]
        loaded_at = request.headers.get(LOADED_AT_HEADER)
        product_id = kwargs.get("product_id")
        if request.method == "POST" and loaded_at and isinstance(product_id, int):
            current = (
                Product.objects.filter(pk=product_id).values_list("updated_at", flat=True).first()
            )
            request.page_in_sync = current is not None and current.isoformat() == loaded_at  # type: ignore[attr-defined]
