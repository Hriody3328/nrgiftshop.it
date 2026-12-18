"""Cart: parse, rate limit, call the cart services, render (plan-005 B3, D0008).

HTMX requests get the drawer partial (200 even when a notice such as "Only N available." has to
be shown, because htmx swaps only 2xx / 422) plus `HX-Trigger {"cart:count": n}`. A plain form
post (no JS) is answered with 303 to the cart page, or with the cart page itself and the real
status (409 / 422 / 429) when something has to be said. A JSON body (`Content-Type:
application/json`) gets JSON and the real status. Every endpoint is 404 while the cart is off.
"""

import json
import math
from typing import Any

from allauth.core.internal.httpkit import get_client_ip
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.audit.context import ip_key as make_ip_key
from apps.core import ratelimit
from apps.marketing.presenter import CouponLine
from apps.orders import gate
from apps.orders.cart import services
from apps.orders.cart import session as cart_session
from apps.orders.cart.selectors import cart_view, current_cart
from apps.orders.errors import QuoteRefused, ValidationFailed
from apps.orders.models import Cart, CartItem
from apps.stock.errors import ShortStockError
from apps.storefront import coupon_context
from apps.storefront.forms_cart import CartItemForm, check_json_keys

WINDOW = 600  # 10 minutes


def _scopes(ip: str, ses: str) -> list[ratelimit.Scope]:
    return [
        ratelimit.Scope("cart:ip", ip, 120, WINDOW),
        ratelimit.Scope("cart:ses", ses, 60, WINDOW),
    ]


def _is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def _is_json(request: HttpRequest) -> bool:
    return request.content_type == "application/json"


def _require_cart() -> None:
    if not gate.cart_enabled():
        raise Http404


def _finish(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    patch_vary_headers(response, ("HX-Request",))
    return response


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def _cart_page_url() -> str:
    return reverse("storefront:cart")


def _render_cart(
    request: HttpRequest,
    *,
    notices: list[str] | None = None,
    status: int = 200,
    htmx: bool,
    coupon_line: CouponLine | None = None,
    coupon_limit: str = "",
) -> HttpResponse:
    """The drawer partial (htmx) or the full cart page, with the current cart. The coupon comes
    from the session; `coupon_line` replaces what the quote says (a code that failed the format),
    `coupon_limit` is the rate-limit message shown inside the coupon block."""
    cart = current_cart(request)
    dropped = services.drop_unbuyable(cart) if cart is not None else []
    dropped += services.pop_merge_notices(request.session)
    view = cart_view(cart, **coupon_context.pricing_kwargs(request))
    q = view.quote
    context: dict[str, Any] = {
        "view": view,
        "notices": _unique([*(notices or []), *dropped, *view.notices]),
        "in_drawer": htmx,
        "page_key": "cart",
        "goods_total": q.subtotal - q.coupon_discount,  # what the free-shipping bar compares (K9)
        "coupon_line": coupon_line or coupon_context.line_for(request, q),
        "coupon_limit": coupon_limit,
    }
    template = "storefront/cart/drawer.html" if htmx else "storefront/cart/page.html"
    response = render(request, template, context, status=status)
    if htmx:
        response["HX-Trigger"] = json.dumps({"cart:count": view.count})
    return _finish(response)


def _json_error(status: int, **body: Any) -> JsonResponse:
    return _finish(JsonResponse(body, status=status))


def _answer(
    request: HttpRequest,
    *,
    ok: bool = True,
    status: int = 200,
    notice: str = "",
    extra: dict[str, Any] | None = None,
) -> HttpResponse:
    """One answer for every outcome of a cart POST. `ok` with no notice is a plain success."""
    if _is_json(request):
        cart = current_cart(request)
        count = cart_view(cart).count
        body: dict[str, Any] = {"count": count, **(extra or {})}
        if notice:
            body["error" if not ok else "notice"] = notice
        return _json_error(status, **body)
    notices = [notice] if notice else []
    if _is_htmx(request):
        return _render_cart(request, notices=notices, htmx=True)  # always 200: htmx swaps it
    if ok and not notice:
        return _finish(HttpResponseRedirect(_cart_page_url(), status=303))
    return _render_cart(request, notices=notices, status=status, htmx=False)


def _limited(request: HttpRequest) -> HttpResponse | None:
    """Rate limit, outside any transaction (the limiter refuses to run inside one)."""
    ip = make_ip_key(get_client_ip(request))
    ses = cart_session.session_hash(request.session, create=True) or ""
    verdict = ratelimit.check_all(_scopes(ip, ses))
    if verdict.allowed:
        return None
    wait = max(1, math.ceil(verdict.retry_after))
    notice = _("Too many requests. Please wait a moment and try again.")
    if _is_json(request):
        response: HttpResponse = _json_error(429, error=notice)
    elif _is_htmx(request):
        response = _finish(HttpResponse(notice, status=429, content_type="text/plain"))
    else:
        response = _render_cart(request, notices=[notice], status=429, htmx=False)
    response["Retry-After"] = str(wait)
    return response


def _parse(request: HttpRequest, *, variant_id: int | None, qty_required: bool) -> Any:
    """(form, error response). JSON bodies may carry only the four allowed keys (else 400)."""
    if _is_json(request):
        try:
            data = dict(check_json_keys(json.loads(request.body or b"null")))
        except (ValueError, UnicodeDecodeError):
            raise _BadBody from None
    else:
        data = request.POST.copy()
    if variant_id is not None:
        data["variant_id"] = variant_id
    return CartItemForm(data, qty_required=qty_required)


class _BadBody(Exception):
    pass


def _first(errors: dict[str, list[str]]) -> str:
    for messages in errors.values():
        for message in messages:
            return _(str(message))
    return _("Enter a valid quantity.")


def _short(n: int, by: str = "stock") -> str:
    if n <= 0:
        return _("Sold out")
    if by == "line":
        return _("Maximum %(n)s per item.") % {"n": n}
    return _("Only %(n)d available.") % {"n": n}


def _invalid(request: HttpRequest, message: str) -> HttpResponse:
    return _answer(request, ok=False, status=422, notice=message)


def _guard(request: HttpRequest, variant_id: int | None, qty_required: bool) -> Any:
    """Gate, rate limit and parsing shared by add / update. Returns (form, None) or (None, resp)."""
    _require_cart()
    limited = _limited(request)
    if limited is not None:
        return None, limited
    try:
        return _parse(request, variant_id=variant_id, qty_required=qty_required), None
    except _BadBody:
        return None, _json_error(400, error=_("Invalid request."))


@require_http_methods(["GET", "HEAD"])
def cart(request: HttpRequest) -> HttpResponse:
    _require_cart()
    return _render_cart(request, htmx=_is_htmx(request))


@require_http_methods(["POST"])
def cart_add(request: HttpRequest) -> HttpResponse:
    form, refused = _guard(request, None, False)
    if refused is not None:
        return refused
    if not form.is_valid():
        return _invalid(request, _("Enter a valid quantity."))
    data = form.cleaned_data
    cart_obj = current_cart(request, create=True)
    if cart_obj is None:  # create=True never returns None; keeps the type honest
        raise Http404
    try:
        added = services.add_item(
            cart_obj, data["variant_id"], data["qty"], data["gift_note"], data["gift_wrap"]
        )
    except ShortStockError as exc:
        return _answer(request, ok=False, status=409, notice=_short(exc.available))
    except QuoteRefused as exc:
        return _answer(request, ok=False, status=409, notice=_(str(exc)))
    except ValidationFailed as exc:
        return _invalid(request, _first(exc.errors))
    if added.capped_to is not None:
        return _answer(
            request,
            ok=False,
            status=409,
            notice=_short(added.capped_to, added.capped_by),
            extra={"qty": added.qty, "available": added.capped_to},
        )
    return _answer(request, extra={"qty": added.qty})


def _own_cart(request: HttpRequest) -> Cart:
    cart_obj = current_cart(request)
    if cart_obj is None:
        raise Http404
    return cart_obj


@require_http_methods(["POST"])
def cart_update(request: HttpRequest, variant_id: int) -> HttpResponse:
    form, refused = _guard(request, variant_id, True)
    if refused is not None:
        return refused
    if not form.is_valid():
        return _invalid(request, _("Enter a valid quantity."))
    data = form.cleaned_data
    # The gift fields change only when the request carried them (an unchecked box is absent):
    # the per-line gift form sends `gift_note` together with the checkbox, the stepper neither.
    has_note = form.has("gift_note")
    try:
        added = services.set_item(
            _own_cart(request),
            variant_id,
            data["qty"],
            data["gift_note"] if has_note else None,
            data["gift_wrap"] if has_note or form.has("gift_wrap") else None,
        )
    except CartItem.DoesNotExist:
        raise Http404 from None
    except ShortStockError as exc:
        return _answer(request, ok=False, status=409, notice=_short(exc.available))
    except QuoteRefused as exc:
        return _answer(request, ok=False, status=409, notice=_(str(exc)))
    except ValidationFailed as exc:
        return _invalid(request, _first(exc.errors))
    if added.capped_to is not None:
        return _answer(
            request,
            ok=False,
            status=409,
            notice=_short(added.capped_to, added.capped_by),
            extra={"qty": added.qty, "available": added.capped_to},
        )
    return _answer(request, extra={"qty": added.qty})


@require_http_methods(["POST"])
def cart_remove(request: HttpRequest, variant_id: int) -> HttpResponse:
    _require_cart()
    limited = _limited(request)
    if limited is not None:
        return limited
    try:
        services.remove_item(_own_cart(request), variant_id)
    except CartItem.DoesNotExist:
        raise Http404 from None
    return _answer(request)
