"""The pay page (plan-006 F3, F9, S12, S21): pays the BALANCE of one order and shows nothing else.

Reached from the tracking page (a viewer: `can_view`) or from a staff QR (`?p=<token>`, a
pay-only grant). The token is checked, turned into a session pay grant and stripped from the URL
by a redirect with `Referrer-Policy: no-referrer`. Everything else is 404, like a missing order.
No items, address, pickup PIN, email or name is rendered here (A11). Read-only: nothing here
changes an order or a payment.
"""

from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.middleware.csp import get_nonce
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from apps.core import ratelimit
from apps.orders.models import Order
from apps.orders.selectors import can_view
from apps.orders.services import pay_token
from apps.payments.csp import with_paypal_csp
from apps.payments.selectors import pay_page_context, sdk_config
from apps.storefront.forms_checkout import ORDER_NUMBER

from .checkout import client_ip, harden, too_many

WINDOW = 600
IP_LIMIT = 60
ORDER_LIMIT = 120


def _order_limited(number: str) -> ratelimit.Result | None:
    """The shared per-order scope, hit only AFTER the caller proved access to the order, so a
    stranger's guesses (all 404) cannot fill the real customer's bucket. None = allowed."""
    verdict = ratelimit.hit("pay:order", number, limit=ORDER_LIMIT, window_seconds=WINDOW)
    return None if verdict.allowed else verdict


@require_http_methods(["GET", "HEAD"])
@with_paypal_csp
def pay(request: HttpRequest, number: str) -> HttpResponse:
    if not ORDER_NUMBER.match(number):
        raise Http404
    # per-client scope first, then lookup and access (reads only), then the shared order scope
    blocked = ratelimit.hit("pay:ip", client_ip(request), limit=IP_LIMIT, window_seconds=WINDOW)
    if not blocked.allowed:
        return too_many(blocked)
    order = Order.objects.filter(number=number).first()
    if order is None:
        raise Http404
    token = request.GET.get("p")
    viewer = token is None and can_view(request, order)
    if token is not None:
        if not pay_token.verify_pay_token(order, token) or order.pay_token_expires_at is None:
            raise Http404
    elif not viewer and not pay_token.has_pay_grant(request.session, order):
        raise Http404
    blocked_order = _order_limited(number)
    if blocked_order is not None:
        return too_many(blocked_order)
    if token is not None:
        pay_token.set_pay_grant(
            request.session, order.pk, order.pay_token_hash, order.pay_token_expires_at
        )
        return harden(HttpResponseRedirect(request.path), referrer="no-referrer")  # token stripped
    ctx = pay_page_context(order, request)
    ctx.update(
        {
            "page_key": "checkout",
            "csp_nonce": get_nonce(request),
            "sdk": sdk_config(order),
            # a pay grant dies with the capture (single use): reload only where the page survives
            "reload_after_pay": viewer,
        }
    )
    return harden(render(request, "storefront/payments/pay_page.html", ctx))
