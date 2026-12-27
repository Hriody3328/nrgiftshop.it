"""My orders, reorder, cancellation request and the printable receipt (plan-007 S1).

The order page itself is the tracking page (`tracking.render_order`); this module holds the list
and the owner's actions. A foreign or missing order number answers the same 404 (S06)."""

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.orders.cart.reorder import reorder_into_cart
from apps.orders.customer_selectors import customer_orders, receipt_view
from apps.orders.errors import OrderError, TransitionRefused, ValidationFailed
from apps.orders.models import Order
from apps.orders.selectors import can_view
from apps.orders.services.cancel_request import (
    CancelNotAllowed,
    OrderNotFound,
    request_cancellation,
)
from apps.storefront.decorators import customer_required
from apps.storefront.forms_account import CancelRequestForm
from apps.storefront.forms_checkout import ORDER_NUMBER

from .account import _user, page, see_other, write_limited
from .checkout import harden, unfinished_sale
from .tracking import STATUS_LABELS, _label, render_order

HOUR = 3600
CANCEL_LIMIT = 5  # cancellation requests per hour per account


def _own_order(request: HttpRequest, number: str) -> Order:
    if not ORDER_NUMBER.match(number):
        raise Http404
    found = Order.objects.filter(number=number, user_id=request.user.pk).first()
    if found is None or unfinished_sale(found):
        raise Http404
    return found


@customer_required
@require_http_methods(["GET", "HEAD"])
def orders(request: HttpRequest) -> HttpResponse:
    raw = request.GET.get("page", "1")
    if not (raw.isascii() and raw.isdigit()):
        raise Http404
    result = customer_orders(request.user.pk, int(raw))
    if result.out_of_range:
        raise Http404
    rows = [{"row": r, "status_label": _label(STATUS_LABELS, r.status)} for r in result.rows]
    ctx = {"orders": result, "rows": rows, "nav": "orders"}
    return page(request, "storefront/account/orders.html", ctx)


@customer_required
@require_POST
def reorder(request: HttpRequest, number: str) -> HttpResponse:
    found = _own_order(request, number)
    order_url = reverse("storefront:order", args=[found.number])
    try:
        result = reorder_into_cart(order=found, user=request.user)
    except OrderNotFound:
        raise Http404 from None
    except TransitionRefused:
        messages.error(request, _("The cart is not available right now."))
        return see_other(order_url)
    if result.added:
        messages.success(request, _("The items are in your cart at today's prices."))
    if result.capped:
        messages.warning(
            request,
            _("Fewer units than before were added for: %(names)s.")
            % {"names": ", ".join(result.capped)},
        )
    if result.skipped:
        messages.warning(
            request,
            _("Not available right now, so not added: %(names)s.")
            % {"names": ", ".join(result.skipped)},
        )
    if result.cart_full:
        messages.warning(request, _("Your cart is full, so some items were left out."))
    if not result.added:
        return see_other(order_url)
    return see_other(reverse("storefront:cart"))


@customer_required
@require_POST
def cancel_request(request: HttpRequest, number: str) -> HttpResponse:
    found = _own_order(request, number)
    form = CancelRequestForm(request.POST)
    if not form.is_valid():
        return render_order(request, found, status=422, cancel_form=form)
    limited = write_limited(request, "order:cancel", CANCEL_LIMIT, HOUR)
    if limited is not None:
        return limited
    try:
        result = request_cancellation(
            order_id=found.pk, customer=_user(request), reason=form.cleaned_data["reason"]
        )
    except OrderNotFound:
        raise Http404 from None
    except CancelNotAllowed:
        return render_order(
            request,
            found,
            status=409,
            cancel_error=_("This order can no longer be cancelled from here. Please contact us."),
        )
    except ValidationFailed:
        form.add_error("reason", _("This text is too long."))
        return render_order(request, found, status=422, cancel_form=form)
    except OrderError:
        raise Http404 from None
    if result.already:
        messages.info(request, _("You have already asked to cancel this order."))
    else:
        messages.success(request, _("We have received your request. We will confirm by email."))
    return see_other(reverse("storefront:order", args=[found.number]))


@require_http_methods(["GET", "HEAD"])
def receipt(request: HttpRequest, number: str) -> HttpResponse:
    """Owner or session grant only; anyone else gets the same 404 as a missing order."""
    if not ORDER_NUMBER.match(number):
        raise Http404
    found = Order.objects.filter(number=number).first()
    if found is None or not can_view(request, found) or unfinished_sale(found):
        raise Http404
    ctx = {"page_key": "tracking", "r": receipt_view(found)}
    return harden(render(request, "storefront/orders/receipt.html", ctx))
