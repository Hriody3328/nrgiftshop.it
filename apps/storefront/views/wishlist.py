"""Wishlist page (a shell filled by wishlist.js from localStorage) and its cards fragment."""

import json
import math
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache

from apps.accounts.models import Role, User
from apps.catalogue.public_selectors import public_products, with_card_related
from apps.catalogue.services import wishlist as wishlist_service
from apps.catalogue.wishlist_selectors import MAX_ITEMS, ids_for
from apps.core import ratelimit
from apps.stock.selectors.stock import annotate_product_stock
from apps.storefront.forms_wishlist import (
    WishlistItemForm,
    WishlistQueryForm,
    WishlistSyncForm,
)
from apps.storefront.selectors.cards import ShopCard, shop_cards


def wishlist(request: HttpRequest) -> HttpResponse:
    return render(request, "storefront/wishlist.html", {"page_key": "wishlist"})


def wishlist_cards(request: HttpRequest) -> HttpResponse:
    """Cards of the public products among `ids`, in the order given. Others are dropped."""
    form = WishlistQueryForm(request.GET)
    form.is_valid()
    ids: list[int] = form.cleaned_data.get("ids", [])
    cards: list[ShopCard] = []
    if ids:
        lang = "en" if (get_language() or "it").startswith("en") else "it"
        qs = annotate_product_stock(with_card_related(public_products().filter(pk__in=ids)))
        position = {pk: i for i, pk in enumerate(ids)}
        cards = sorted(shop_cards(qs, lang=lang), key=lambda c: position[c.product_id])
    return render(request, "storefront/wishlist/_cards.html", {"cards": cards})


# --- JSON sync (F16) --------------------------------------------------------------------------

SYNC_LIMIT = 20  # per user per minute
ITEM_LIMIT = 60


def _json(status: int, body: dict[str, Any]) -> JsonResponse:
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _account(request: HttpRequest) -> User:
    """The real User row (the services use `type(user)`, which a lazy request.user breaks)."""
    return User.objects.get(pk=_uid(request))


def _uid(request: HttpRequest) -> int:
    pk = request.user.pk
    if pk is None:  # unreachable after the guard; keeps the types honest
        raise Http404
    return int(pk)


def _state(ids: list[int]) -> JsonResponse:
    return _json(200, {"ids": ids, "count": len(ids), "max": MAX_ITEMS})


def _guard(
    request: HttpRequest, methods: tuple[str, ...], scope: str, limit: int
) -> JsonResponse | None:
    """404 when accounts are off, then method, customer-only and rate-limit checks."""
    if not getattr(settings, "CUSTOMER_ACCOUNTS_ENABLED", False):
        raise Http404
    if request.method not in methods:
        response = _json(405, {"code": "method_not_allowed"})
        response["Allow"] = ", ".join(methods)
        return response
    user = request.user
    if not user.is_authenticated:
        return _json(401, {"code": "login_required"})
    if getattr(user, "role", None) != Role.CUSTOMER:
        return _json(403, {"code": "not_customer"})
    verdict = ratelimit.check_all([ratelimit.Scope(scope, str(_uid(request)), limit, 60)])
    if not verdict.allowed:
        response = _json(429, {"code": "rate_limited"})
        response["Retry-After"] = str(max(1, math.ceil(verdict.retry_after)))
        return response
    return None


def _body(request: HttpRequest) -> dict[str, Any] | None:
    """The JSON object of a POST, or None when the type, size or shape is wrong."""
    if (request.content_type or "").lower() != "application/json":
        return None
    try:
        data = json.loads(request.body[:20_000] or b"null")
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


@never_cache
def wishlist_sync(request: HttpRequest) -> HttpResponse:
    """GET: the account list. POST `{"ids": [...]}` (newest first): merge a guest list."""
    refused = _guard(request, ("GET", "POST"), "wish:sync", SYNC_LIMIT)
    if refused:
        return refused
    if request.method == "GET":
        return _state(ids_for(_uid(request)))
    data = _body(request)
    form = WishlistSyncForm(data or {})
    if data is None or not form.is_valid():
        return _json(400, {"code": "bad_request"})
    try:
        ids = wishlist_service.merge(_account(request), form.cleaned_data["ids"])
    except wishlist_service.NotCustomer:
        return _json(403, {"code": "not_customer"})
    return _state(ids)


@never_cache
def wishlist_items(request: HttpRequest) -> HttpResponse:
    """POST `{"product_id": n, "on": bool}`: add or remove one product."""
    refused = _guard(request, ("POST",), "wish:item", ITEM_LIMIT)
    if refused:
        return refused
    data = _body(request)
    form = WishlistItemForm(data or {})
    if data is None or not form.is_valid():
        return _json(400, {"code": "bad_request"})
    user = _account(request)
    pid: int = form.cleaned_data["product_id"]
    try:
        if form.cleaned_data["on"]:
            ids = wishlist_service.add(user, pid)
        else:
            ids = wishlist_service.remove(user, pid)
    except wishlist_service.NotCustomer:
        return _json(403, {"code": "not_customer"})
    except wishlist_service.WishlistProductNotFound:
        return _json(404, {"code": "not_found"})
    except wishlist_service.WishlistFull:
        return _json(409, {"code": "limit", "max": MAX_ITEMS})
    return _state(ids)
