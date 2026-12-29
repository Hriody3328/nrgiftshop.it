"""Edit the details of an online order (plan-022 WP5): GET the form, POST to save.

Staff and owner. The view parses and shows; `apps.orders.services.details.edit_details` decides
(status, shipment, who may change the address, the CAP rule, the stale stamp). Answers: 422 with
the field errors, 409 with the fresh values after someone else saved first, 303 to the order on
success (also when nothing changed: a double tap is a success). The order page opens the form in
its dialog (`?modal=1`); a direct visit gets the full page."""

from typing import Any

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.accounts.permissions import require_role
from apps.orders import details_selectors
from apps.orders.errors import OrderError, StaleOrder, ValidationFailed
from apps.orders.models import DETAIL_FIELDS, Order
from apps.orders.services import details
from apps.portal.dialogs import in_modal
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from . import present
from .forms_details import DetailsForm
from .views import detail_url, fail, protect, to_order


def _page(
    request: HttpRequest,
    order: Order,
    form: DetailsForm,
    access: details_selectors.EditAccess,
    *,
    status: int = 200,
    error_lines: list[str] | None = None,
    stale: bool = False,
) -> HttpResponse:
    groups = form.groups()
    context: dict[str, Any] = {
        "order": order,
        "number": order.number,
        "form": form,
        "contact_fields": groups["contact"],
        "address_fields": groups["address"],
        "address_locked": order.delivery_method != "pickup"
        and not any(f.startswith("addr_") and f != "addr_notes" for f in form.fields),
        "paid": access.paid,
        "error_lines": error_lines or [],
        "stale": stale,
        "action": reverse("portal:order_details", kwargs={"number": order.number}),
        "back_url": detail_url(order.number),
    }
    name = "_details_modal" if in_modal(request) else "details"
    response = render(request, f"portal/orders/{name}.html", context, status=status)
    return protect(response)


def _fresh_form(order: Order, allowed: frozenset[str]) -> DetailsForm:
    initial = {f: getattr(order, f) for f in DETAIL_FIELDS if f in allowed}
    initial["details_version"] = details_selectors.details_version(order.pk)
    return DetailsForm(initial=initial, allowed=allowed)


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def order_details(request: HttpRequest, number: str) -> HttpResponse:
    order = Order.objects.filter(number=number).first()
    if order is None:
        raise Http404("No such order")
    actor = present.current_user(request)
    access = details_selectors.edit_access(order, actor)
    if not access.allowed:
        messages.error(request, _("The details of this order can't be changed now."))
        return to_order(request, number)
    if request.method == "GET":
        return _page(request, order, _fresh_form(order, access.fields), access)

    form = DetailsForm(request.POST, allowed=access.fields)
    if not form.is_valid():
        return _page(request, order, form, access, status=422)
    try:
        details.edit_details(
            order,
            actor=actor,
            values=form.values(),
            details_version=form.cleaned_data["details_version"],
        )
    except StaleOrder:
        fresh = Order.objects.get(pk=order.pk)
        fresh_access = details_selectors.edit_access(fresh, actor)
        if not fresh_access.allowed:
            messages.error(request, _("The details of this order can't be changed now."))
            return to_order(request, number)
        return _page(
            request,
            fresh,
            _fresh_form(fresh, fresh_access.fields),
            fresh_access,
            status=409,
            stale=True,
        )
    except ValidationFailed as exc:
        lines: list[str] = []
        for key, items in exc.errors.items():
            for text in items:
                if key in form.fields:
                    form.add_error(key, translate(text))
                else:
                    lines.append(translate(text))
        return _page(request, order, form, access, status=422, error_lines=lines)
    except OrderError as exc:
        fail(request, exc)  # a permission error is a 403; the rest is shown on the order
        return to_order(request, number)
    messages.success(request, _("Details saved."))
    return to_order(request, number)
