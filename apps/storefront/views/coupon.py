"""Apply / remove a discount code in the cart and at checkout (plan-011 C3, K23, K24, R1, R10).

Thin: the form reads one field, `apps.marketing.session` keeps the code, the pricing engine
decides what it is worth (these views never see a price). Rate limit first, outside any
transaction. With HTMX every outcome is a 200 (htmx swaps 2xx), the limit message sits inside
the coupon block; without JS the limit is a real 429 and a bad format a 422. A guest's
per-customer and personal checks stay "pending" until placement (R1): no email is read here.
"""

import math
from typing import Any

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from apps.marketing import session
from apps.marketing.presenter import CouponLine
from apps.orders import gate
from apps.orders.cart.selectors import current_cart
from apps.storefront import coupon_context
from apps.storefront.forms_checkout import CheckoutForm, QuoteForm
from apps.storefront.forms_coupon import CouponForm
from apps.storefront.views import checkout as checkout_views
from apps.storefront.views.cart import (
    _cart_page_url,
    _finish,
    _is_htmx,
    _render_cart,
    _require_cart,
)


def _limit_text() -> str:
    return gettext("Too many attempts. Please try again in a few minutes.")


def _wait(verdict: Any) -> int:
    return max(1, math.ceil(verdict.retry_after))


# --- cart (drawer and page) --------------------------------------------------------------------
@require_POST
def cart_coupon(request: HttpRequest) -> HttpResponse:
    _require_cart()
    htmx = _is_htmx(request)
    verdict = session.check_rate(request)  # outside any transaction
    if not verdict.allowed:
        response = _render_cart(
            request, htmx=htmx, status=200 if htmx else 429, coupon_limit=_limit_text()
        )
        if not htmx:
            response["Retry-After"] = str(_wait(verdict))
        return response
    form = CouponForm(request.POST)
    code = form.normalized()
    if code is None:  # fails the K1 format: refused with no lookup; the old code goes too
        session.clear_code(request)
        return _render_cart(
            request,
            htmx=htmx,
            status=200 if htmx else 422,
            coupon_line=coupon_context.invalid_line(form.typed()),
        )
    session.set_code(request, code)
    if htmx:
        return _render_cart(request, htmx=True)
    return _finish(HttpResponseRedirect(_cart_page_url(), status=303))


@require_POST
def cart_coupon_remove(request: HttpRequest) -> HttpResponse:
    _require_cart()
    session.clear_code(request)
    if _is_htmx(request):
        return _render_cart(request, htmx=True)
    return _finish(HttpResponseRedirect(_cart_page_url(), status=303))


# --- checkout ----------------------------------------------------------------------------------
def _summary(
    request: HttpRequest,
    values: tuple[str, str, str],
    *,
    line: CouponLine | None = None,
    limit: str = "",
) -> HttpResponse:
    """The re-priced summary block (same shape as `checkout/quote/`, OOB fingerprint included)."""
    delivery, cap, option = values
    ctx = checkout_views._page_context(
        request,
        current_cart(request),
        delivery=delivery,
        cap=cap,
        option=option,
        oob=True,
        coupon_line=line,
        coupon_limit=limit,
    )
    return checkout_views.harden(render(request, "storefront/checkout/_summary.html", ctx))


def _page(
    request: HttpRequest, values: tuple[str, str, str], status: int, notice: str, wait: int = 0
) -> HttpResponse:
    """No JS: the whole checkout page again with the real status and the message on top."""
    delivery, cap, option = values
    form = CheckoutForm(
        initial={"delivery_method": delivery, "cap": cap, "payment_option": option},
        user=checkout_views._customer(request),
    )
    return checkout_views._render_page(
        request,
        current_cart(request),
        form,
        key=checkout_views._binding_key(request),
        outcome=checkout_views._Outcome(status, [notice], retry_after=str(wait) if wait else ""),
        delivery_option=values,
    )


def _values(request: HttpRequest) -> tuple[str, str, str]:
    """(delivery, cap, option) as posted; a saved address brings its own CAP (D4)."""
    delivery, cap, option = QuoteForm(request.POST).values()
    cap = checkout_views._saved_cap(request, delivery, request.POST.get("saved_address"), cap)
    return delivery, cap, option


def _back_to_checkout() -> HttpResponse:
    return checkout_views._see_other(reverse("storefront:checkout"))


@require_POST
def checkout_coupon(request: HttpRequest) -> HttpResponse:
    if not gate.checkout_open():
        return checkout_views._closed(request, 403)
    htmx = _is_htmx(request)
    values = _values(request)
    verdict = session.check_rate(request)  # outside any transaction
    if not verdict.allowed:
        if htmx:
            return _summary(request, values, limit=_limit_text())
        return _page(request, values, 429, _limit_text(), _wait(verdict))
    form = CouponForm(request.POST)
    code = form.normalized()
    if code is None:  # a hard refusal: the previous code must not keep pricing the cart
        session.clear_code(request)
        line = coupon_context.invalid_line(form.typed())
        if htmx:
            return _summary(request, values, line=line)
        return _page(request, values, 422, line.message)
    session.set_code(request, code)
    if htmx:
        return _summary(request, values)
    return _back_to_checkout()


@require_POST
def checkout_coupon_remove(request: HttpRequest) -> HttpResponse:
    if not gate.checkout_open():
        return checkout_views._closed(request, 403)
    session.clear_code(request)
    if _is_htmx(request):
        return _summary(request, _values(request))
    return _back_to_checkout()
