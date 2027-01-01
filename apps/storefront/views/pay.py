"""The pay page (plan-006 F3, F9, S12, S21): pays the BALANCE of one order and shows nothing else.

Reached from the tracking page (a viewer: `can_view`) or from a staff QR (`?p=<token>`, a
pay-only grant). The token is checked, turned into a session pay grant and stripped from the URL
by a redirect with `Referrer-Policy: no-referrer`. Everything else is 404, like a missing order;
a QR link that does not work says "ask the shop" (the same page whether the order exists or not).
The QR of a counter sale (plan-024) redirects to the page in the phone's own language.
No items, address, pickup PIN, email or name is rendered here (A11). Read-only: nothing here
changes an order or a payment.
"""

from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, QueryDict
from django.middleware.csp import get_nonce
from django.shortcuts import render
from django.urls import reverse
from django.utils import translation
from django.views.decorators.http import require_http_methods

from apps.core import ratelimit
from apps.orders.models import Channel, Order
from apps.orders.selectors import can_view
from apps.orders.services import pay_token
from apps.payments.csp import COOP, paypal_csp
from apps.payments.selectors import pay_page_context, sdk_config
from apps.storefront.forms_checkout import ORDER_NUMBER

from .checkout import client_ip, harden, too_many, unfinished_sale

WINDOW = 600
IP_LIMIT = 60
ORDER_LIMIT = 120


def _order_limited(number: str) -> ratelimit.Result | None:
    """The shared per-order scope, hit only AFTER the caller proved access to the order, so a
    stranger's guesses (all 404) cannot fill the real customer's bucket. None = allowed."""
    verdict = ratelimit.hit("pay:order", number, limit=ORDER_LIMIT, window_seconds=WINDOW)
    return None if verdict.allowed else verdict


def _phone_language(request: HttpRequest) -> str:
    """The phone's own choice (language cookie, else Accept-Language), not the link's prefix."""
    return translation.get_language_from_request(request)


def _dead_qr(request: HttpRequest) -> HttpResponse:
    """The 404 of a QR that no longer works: no reason given, and the query is dropped first
    so the layout's own links cannot repeat the token."""
    request.GET = QueryDict()
    request.META["QUERY_STRING"] = ""
    with translation.override(_phone_language(request)):
        ctx = {"page_key": "checkout"}
        return harden(render(request, "storefront/payments/qr_dead.html", ctx, status=404))


@require_http_methods(["GET", "HEAD"])
def pay(request: HttpRequest, number: str) -> HttpResponse:
    response = _pay(request, number)
    if response.status_code != 404:  # only a page that may pay loads PayPal (S21)
        response._csp_config = paypal_csp()  # type: ignore[attr-defined]
        response["Cross-Origin-Opener-Policy"] = COOP
    return response


def _pay(request: HttpRequest, number: str) -> HttpResponse:
    if not ORDER_NUMBER.match(number):
        raise Http404
    # per-client scope first, then lookup and access (reads only), then the shared order scope
    blocked = ratelimit.hit("pay:ip", client_ip(request), limit=IP_LIMIT, window_seconds=WINDOW)
    if not blocked.allowed:
        return too_many(blocked)
    order = Order.objects.filter(number=number).first()
    token = request.GET.get("p")
    if order is None:
        if token is not None:
            return _dead_qr(request)
        raise Http404
    viewer = token is None and can_view(request, order) and not unfinished_sale(order)
    if token is not None:
        if not pay_token.verify_pay_token(order, token) or order.pay_token_expires_at is None:
            return _dead_qr(request)
    elif not viewer and not pay_token.has_pay_grant(request.session, order):
        # a phone that had this counter sale open (its own session) reloads a finished QR
        if order.channel == Channel.STORE and str(order.pk) in request.session.get(
            pay_token.PAY_GRANT_KEY, {}
        ):
            return _dead_qr(request)
        raise Http404
    blocked_order = _order_limited(number)
    if blocked_order is not None:
        return too_many(blocked_order)
    if token is not None:
        pay_token.set_pay_grant(
            request.session, order.pk, order.pay_token_hash, order.pay_token_expires_at
        )
        target = request.path
        if order.channel == Channel.STORE:
            with translation.override(_phone_language(request)):
                target = reverse("storefront:order_pay", args=[order.number])
        return harden(HttpResponseRedirect(target), referrer="no-referrer")  # token stripped
    ctx = pay_page_context(order, request)
    ctx.update(
        {
            "page_key": "checkout",
            "csp_nonce": get_nonce(request),
            "sdk": sdk_config(order),
            # only for who may open that page: a pay grant alone may not
            "order_url": reverse("storefront:order", args=[order.number]) if viewer else "",
            # a pay grant dies with the capture (single use): reload only where the page survives
            "reload_after_pay": viewer and order.channel != Channel.STORE,
        }
    )
    return harden(render(request, "storefront/payments/pay_page.html", ctx))
