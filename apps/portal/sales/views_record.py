"""Record payment (plan-008 F07, A4): find an order that still owes money, then open its detail
page at `#pay`. The form that writes the payment lives on the detail page (A3); this page only
searches. Thin: `orders.portal_selectors.payable_orders`."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.accounts.permissions import require_role
from apps.orders.portal_selectors import payable_orders
from apps.portal.views import PORTAL_ROLES

from .forms import private_page

MAX_QUERY = 100


@require_role(*PORTAL_ROLES)
@require_GET
@private_page
def record_payment(request: HttpRequest) -> HttpResponse:
    q = request.GET.get("q", "").strip()[:MAX_QUERY]
    return render(
        request,
        "portal/record_payment.html",
        {"q": q, "orders": payable_orders(q)},
    )
