"""Order tracking and the resend-link page (plan-005 Build B4, O11, V22).

A guest reaches an order by the token in the email link (`?t=`): it is checked, turned into a
session grant, and stripped from the URL by a redirect. Everything else is 404 so nobody can probe
which order numbers exist. Read-only: nothing here changes an order.
"""

import hashlib
import time

from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from apps.core import ratelimit
from apps.orders import tokens
from apps.orders.models import Order
from apps.orders.selectors import can_view, tracking_view
from apps.payments.selectors import pay_link
from apps.storefront.forms_checkout import ORDER_NUMBER, ResendLinkForm

from .checkout import client_ip, harden, too_many

HOUR = 3600
WINDOW = 600
# every resend POST takes at least this long, match or not, so timing does not reveal whether an
# email placed the order (security L1); tests patch it
ORDER_LINK_MIN_SECONDS = 0.6

STATUS_LABELS = {
    "new": "Received",
    "confirmed": "Confirmed",
    "shipped": "Shipped",
    "ready_for_pickup": "Ready for pickup",
    "delivered": "Delivered",
    "rejected": "Rejected",
    "expired": "Expired",
    "cancelling": "Cancelling",
    "cancelled": "Cancelled",
    "delivery_refused": "Delivery refused",
    "partially_returned": "Partially returned",
    "returned": "Returned",
}
EVENT_LABELS = {
    "placed": "Order placed",
    "auto_confirmed": "Confirmed",
    "confirmed": "Confirmed",
    "shipped": "Shipped",
    "ready_for_pickup": "Ready for pickup",
    "delivered": "Delivered",
    "cancelled": "Cancelled",
    "expired": "Expired",
    "rejected": "Rejected",
    "delivery_refused": "Delivery refused",
    "deposit_received": "Deposit received",
}


def _label(table: dict[str, str], code: str) -> str:
    return gettext(table[code]) if code in table else code


@require_http_methods(["GET", "HEAD"])
def order(request: HttpRequest, number: str) -> HttpResponse:
    if not ORDER_NUMBER.match(number):
        raise Http404
    token = request.GET.get("t")
    if token is not None:
        verdict = ratelimit.hit("trk:ip", client_ip(request), limit=60, window_seconds=WINDOW)
        if not verdict.allowed:
            return too_many(verdict)
        found = Order.objects.filter(number=number).first()
        if found is None or not tokens.verify_token(
            found.access_token_hash, found.token_expires_at, token
        ):
            raise Http404
        tokens.set_grant(request.session, found.pk, found.access_token_hash)
        return harden(
            HttpResponseRedirect(request.path), referrer="no-referrer"
        )  # 302, token stripped
    found = Order.objects.filter(number=number).first()
    if found is None or not can_view(request, found):
        raise Http404
    view = tracking_view(found)
    timeline = [
        {"label": _label(EVENT_LABELS, e["type"]), "at": e["at"], "type": e["type"]}
        for e in view["timeline"]
    ]
    ctx = {
        "page_key": "tracking",
        "order": found,
        "view": view,
        "status_label": _label(STATUS_LABELS, found.status),
        "timeline": timeline,
        "link_url": reverse("storefront:order_link"),
        "pay_link": pay_link(found, request),
        "pay_url": reverse("storefront:order_pay", args=[found.number]),
    }
    return harden(render(request, "storefront/orders/tracking.html", ctx))


def _link_page(
    request: HttpRequest, form: ResendLinkForm, *, status: int = 200, sent: bool = False
) -> HttpResponse:
    ctx = {"page_key": "tracking", "form": form, "sent": sent}
    return harden(render(request, "storefront/orders/link.html", ctx, status=status))


@require_http_methods(["GET", "HEAD", "POST"])
def order_link(request: HttpRequest) -> HttpResponse:
    if request.method != "POST":
        return _link_page(request, ResendLinkForm(), sent=request.GET.get("sent") == "1")
    form = ResendLinkForm(request.POST)
    if not form.is_valid():
        return _link_page(request, form, status=422)
    number = form.cleaned_data["number"]
    # the per-order scope is keyed on (order, email): a stranger guessing numbers cannot burn the
    # real customer's quota
    pair = hashlib.sha256(form.cleaned_data["email"].strip().lower().encode()).hexdigest()
    verdict = ratelimit.check_all(
        [
            ratelimit.Scope("link:ip", client_ip(request), 3, HOUR),
            ratelimit.Scope("link:order", f"{number}:{pair}", 3, HOUR),
        ]
    )  # outside any transaction
    if not verdict.allowed:
        return too_many(verdict)
    # B2 builds `resend.request_link`: atomic, rotates and queues the mail only on a match
    from apps.orders.services import resend

    started = time.monotonic()
    resend.request_link(number, form.cleaned_data["email"])
    remaining = ORDER_LINK_MIN_SECONDS - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)
    response = HttpResponseRedirect(f"{request.path}?sent=1")
    response.status_code = 303
    return harden(response)
