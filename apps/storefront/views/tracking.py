"""Order tracking and the resend-link page (plan-005 Build B4, O11, V22).

A guest reaches an order by the token in the email link (`?t=`): it is checked, turned into a
session grant, and stripped from the URL by a redirect. Everything else is 404 so nobody can probe
which order numbers exist. Read-only: nothing here changes an order.
"""

import hashlib
import time
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from apps.core import ratelimit
from apps.fulfilment.selectors import tracking_for_customer
from apps.orders import return_selectors, tokens
from apps.orders.customer_selectors import owner_extras
from apps.orders.models import Order
from apps.orders.return_selectors import CustomerReturnView
from apps.orders.selectors import can_view, may_see_pickup_pin, tracking_view
from apps.payments.selectors import pay_link
from apps.storefront.decorators import is_customer
from apps.storefront.forms_account import CancelRequestForm
from apps.storefront.forms_checkout import ORDER_NUMBER, ResendLinkForm
from apps.storefront.order_progress import progress_steps

from .checkout import client_ip, harden, too_many, unfinished_sale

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
    "cancel_requested": "Cancellation requested",
    "cancel_request_declined": "Cancellation request declined",
    "return_requested": "Return requested",
    "return_approved": "Return approved",
    "return_rejected": "Return not accepted",
    "return_received": "Return received",
    "return_refunded": "Return refunded",
    "return_closed": "Return closed",
    "partially_returned": "Partially returned",
    "returned": "Returned",
}


# what a return means for the customer: (chip, the next thing that happens)
RETURN_LABELS = {
    "requested": ("Request received", "We are checking your request and will write to you."),
    "approved": ("Approved", "Bring or send the items to our shop with the return number on them."),
    "rejected": ("Not accepted", ""),
    "received": ("Received", "We have the items and are preparing your refund."),
    "refunding": ("Refund on its way", "PayPal is sending your money back."),
    "refunded": ("Completed", ""),
    "closed": ("Closed", ""),
}


def returns_shown(rows: list[CustomerReturnView]) -> list[dict[str, Any]]:
    shown = []
    for row in rows:
        chip, next_step = RETURN_LABELS.get(row.status, (row.status, ""))
        shown.append(
            {"row": row, "chip": gettext(chip), "next": gettext(next_step) if next_step else ""}
        )
    return shown


def login_url(request: HttpRequest, found: Order) -> str:
    """The log-in link of the order page for a visitor; "" when logged in or accounts are off."""
    if not settings.CUSTOMER_ACCOUNTS_ENABLED or request.user.is_authenticated:
        return ""
    query = urlencode({"next": reverse("storefront:order", args=[found.number])})
    return f"{reverse('storefront:login')}?{query}"


def _label(table: dict[str, str], code: str) -> str:
    return gettext(table[code]) if code in table else code


@require_http_methods(["GET", "HEAD"])
def order(request: HttpRequest, number: str) -> HttpResponse:
    """Every refusal looks the same, whether the order exists or not. It is not a dead end: a
    confirmation in the background rotates the token, so a guest's own browser can land here."""
    if not ORDER_NUMBER.match(number):
        raise Http404
    token = request.GET.get("t")
    if token is not None:
        verdict = ratelimit.hit("trk:ip", client_ip(request), limit=60, window_seconds=WINDOW)
        if not verdict.allowed:
            return too_many(verdict)
        found = Order.objects.filter(number=number).first()
        if (
            found is None
            or unfinished_sale(found)
            or not tokens.verify_token(found.access_token_hash, found.token_expires_at, token)
        ):
            return _no_access(request, number)
        tokens.set_grant(request.session, found.pk, found.access_token_hash)
        return harden(
            HttpResponseRedirect(request.path), referrer="no-referrer"
        )  # 302, token stripped
    found = Order.objects.filter(number=number).first()
    if found is None or not can_view(request, found) or unfinished_sale(found):
        return _no_access(request, number)
    return render_order(request, found)


def render_order(
    request: HttpRequest,
    found: Order,
    *,
    status: int = 200,
    cancel_form: CancelRequestForm | None = None,
    cancel_error: str = "",
) -> HttpResponse:
    """The order page. The owning account also gets its extras and actions (plan-007 F11)."""
    view = tracking_view(found, pin_allowed=may_see_pickup_pin(request, found))
    timeline = [
        {"label": _label(EVENT_LABELS, e["type"]), "at": e["at"], "type": e["type"]}
        for e in view["timeline"]
    ]
    user = request.user
    # the extras belong to the account pages: their actions answer 404 / redirect otherwise
    extras = (
        owner_extras(found, user.pk)
        if settings.CUSTOMER_ACCOUNTS_ENABLED and is_customer(request)
        else None
    )
    ctx = {
        "page_key": "tracking",
        "order": found,
        "view": view,
        "status_label": _label(STATUS_LABELS, found.status),
        "timeline": timeline,
        "steps": progress_steps(found.status, found.delivery_method, timeline),
        "nav": "orders",
        "link_url": reverse("storefront:order_link"),
        "pay_link": pay_link(found, request),
        "pay_url": reverse("storefront:order_pay", args=[found.number]),
        "extras": extras,
        "returns": returns_shown(extras.returns) if extras else [],
        # a guest cannot ask online (plan-012 Q12): the page says how to reach the shop instead
        "guest_return": extras is None and return_selectors.can_request_return(found),
        "login_url": login_url(request, found),
        "shipment": tracking_for_customer(found),
        "cancel_form": cancel_form or CancelRequestForm(),
        "cancel_error": cancel_error,
        "cancel_open": cancel_form is not None or bool(cancel_error),
        "contact_url": f"{reverse('storefront:contact')}?order={found.number}",
    }
    return harden(render(request, "storefront/orders/tracking.html", ctx, status=status))


def _link_page(
    request: HttpRequest,
    form: ResendLinkForm,
    *,
    status: int = 200,
    sent: bool = False,
    missing: bool = False,
) -> HttpResponse:
    ctx = {"page_key": "tracking", "form": form, "sent": sent, "missing": missing}
    return harden(render(request, "storefront/orders/link.html", ctx, status=status))


def _no_access(request: HttpRequest, number: str) -> HttpResponse:
    form = ResendLinkForm(initial={"number": number})
    return _link_page(request, form, status=404, missing=True)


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
