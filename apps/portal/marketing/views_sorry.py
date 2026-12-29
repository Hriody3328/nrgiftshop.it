"""Send a sorry coupon for an order (plan-011 D8, Q6). Owner only, behind the password like the
other coupon writes: `require_role(owner)` outermost, the password first (`password_first`,
no `allow_get`; the order page opens the form in its dialog), and a signed issue
time on the form (`formage`). The service re-checks the owner, picks the
recipient (the order's live account, else the order email; an erased address is refused),
creates the personal coupon and queues the mail."""

from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.marketing.errors import CouponNotFound, MarketingError, ValidationFailed
from apps.marketing.models import CouponKind
from apps.marketing.services.personal import send_sorry_coupon
from apps.portal.dialogs import in_modal
from apps.portal.orders import formage, present
from apps.portal.orders.views import detail_url, order_id_of, protect, to_order
from apps.portal.password_step import password_first

from . import texts
from .forms import SorryForm
from .views import fail

SCOPE = "coupon-sorry"
DEFAULT_DAYS = 60


def _page(
    request: HttpRequest,
    number: str,
    form: SorryForm,
    *,
    status: int = 200,
    errors: list[str] | None = None,
) -> HttpResponse:
    context: dict[str, Any] = {
        "number": number,
        "form": form,
        "issued": formage.issue(SCOPE, number),
        "errors": errors or [],
        "kinds": list(texts.KIND_LABELS.items()),
        "action": reverse("portal:coupon_sorry", kwargs={"number": number}),
        "back_url": detail_url(number),
    }
    name = "_sorry_modal" if in_modal(request) else "sorry"
    return protect(render(request, f"portal/coupons/{name}.html", context, status=status))


@require_role(Role.OWNER)
@password_first
@require_http_methods(["GET", "POST"])
def coupon_sorry(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)  # 404 for an unknown number
    if request.method == "GET":
        initial = {"kind": CouponKind.PERCENT, "valid_days": DEFAULT_DAYS}
        return _page(request, number, SorryForm(initial=initial))
    form = SorryForm(request.POST)
    if not formage.is_fresh(SCOPE, request.POST.get("issued", ""), number, request):
        return _page(request, number, form, status=422, errors=[str(formage.TOO_OLD)])
    if not form.is_valid():
        return _page(request, number, form, status=422)
    cd = form.cleaned_data
    try:
        send_sorry_coupon(
            order_id,
            actor=present.current_user(request),
            kind=cd["kind"],
            value=cd["value"] if cd["value"] is not None else 0,
            valid_days=cd["valid_days"] if cd["valid_days"] is not None else DEFAULT_DAYS,
        )
    except ValidationFailed as exc:
        errors = [texts.translate(m) for msgs in exc.errors.values() for m in msgs]
        return _page(request, number, form, status=422, errors=errors)
    except CouponNotFound:
        messages.error(request, _("This order was not found."))
        return to_order(request, number)
    except MarketingError as exc:
        fail(request, exc)
        return to_order(request, number)
    messages.success(request, _("The sorry coupon was created and is on its way to the customer."))
    return to_order(request, number)
