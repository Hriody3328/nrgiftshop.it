"""Sendcloud label actions of the order detail page (plan-008 F17, F18, S08, S09): create, check
again, void and the label PDF. Thin: parse, call `fulfilment.services.labels`, show a message,
303 back to the shipment block. The services lock and decide; the PDF view only checks the role
and that the label belongs to the order in the URL."""

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import require_role
from apps.fulfilment.errors import SendcloudError
from apps.fulfilment.models import ShipmentStatus
from apps.fulfilment.selectors import live_shipment
from apps.fulfilment.services import labels
from apps.orders.errors import OrderError
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from . import forms, present
from .views import detail_url, fail, order_id_of, see_other


def _back(number: str) -> HttpResponse:
    return see_other(detail_url(number, "shipment"))


def _report(request: HttpRequest, form: forms.WeightForm | forms.LabelRefForm) -> None:
    for errors in form.errors.values():
        for text in errors:
            messages.error(request, str(text))


@require_role(*PORTAL_ROLES)
@require_POST
def order_label(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)
    form = forms.WeightForm(request.POST)
    if not form.is_valid():
        _report(request, form)
        return _back(number)
    try:
        shipment = labels.create_label(
            order_id,
            actor=present.current_user(request),
            weight_g=form.cleaned_data["weight_g"],
        )
    except OrderError as exc:
        fail(request, exc)
        return _back(number)
    if shipment.status == ShipmentStatus.LABEL_CREATED:
        messages.success(request, _("Label created. Print it and stick it on the parcel."))
    elif shipment.status == ShipmentStatus.LABEL_PENDING:
        messages.warning(request, _("Sendcloud did not answer. Check again in a moment."))
    elif shipment.status == ShipmentStatus.VOIDED:
        # fixed text + HTTP status / code / field name (never Sendcloud's own words)
        messages.error(request, translate(shipment.void_reason))
    else:
        messages.error(request, _("The label could not be created. Check the page again."))
    return _back(number)


def _posted_live_shipment(request: HttpRequest, number: str) -> forms.LabelRefForm | None:
    """The validated form when the posted shipment is still the live one of this order; else a
    message is queued and None is returned."""
    form = forms.LabelRefForm(request.POST)
    if not form.is_valid():
        _report(request, form)
        return None
    live = live_shipment(order_id_of(number))
    if live is None or live.pk != form.cleaned_data["shipment_id"]:
        messages.error(request, _("This label changed. Check the page again."))
        return None
    return form


@require_role(*PORTAL_ROLES)
@require_POST
def order_label_lookup(request: HttpRequest, number: str) -> HttpResponse:
    form = _posted_live_shipment(request, number)
    if form is None:
        return _back(number)
    try:
        shipment = labels.lookup_pending(
            form.cleaned_data["shipment_id"], actor=present.current_user(request)
        )
    except OrderError as exc:
        fail(request, exc)
        return _back(number)
    if shipment.status == ShipmentStatus.LABEL_PENDING:
        messages.warning(request, _("Sendcloud did not answer. Check again in a moment."))
    elif shipment.status == ShipmentStatus.VOIDED:
        messages.error(request, _("No label was made at Sendcloud. You can create one again."))
    elif shipment.status == ShipmentStatus.LABEL_CREATED:
        messages.success(request, _("Label created. Print it and stick it on the parcel."))
    else:
        messages.error(request, _("The label could not be checked. Check the page again."))
    return _back(number)


@require_role(*PORTAL_ROLES)
@require_POST
def order_label_void(request: HttpRequest, number: str) -> HttpResponse:
    form = _posted_live_shipment(request, number)
    if form is None:
        return _back(number)
    try:
        labels.void_label(
            form.cleaned_data["shipment_id"],
            actor=present.current_user(request),
            reason=form.cleaned_data["reason"],
        )
    except OrderError as exc:
        fail(request, exc)
    except SendcloudError:
        messages.error(request, _("Sendcloud did not answer. Nothing changed, try again."))
    else:
        messages.success(request, _("Label cancelled. You can create a new one."))
    return _back(number)


@require_role(*PORTAL_ROLES)
@require_GET
def order_label_pdf(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)
    shipment = live_shipment(order_id)
    if shipment is None:
        raise Http404("No label")
    try:
        pdf = labels.label_pdf(shipment.pk)
    except labels.NoLabel:
        raise Http404("No label") from None
    except SendcloudError:
        response = render(
            request,
            "portal/orders/label_error.html",
            {"back_url": detail_url(number, "shipment"), "number": number},
            status=502,
        )
        patch_cache_control(response, no_store=True, private=True)
        return response
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="label-{number}.pdf"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    patch_cache_control(response, no_store=True, private=True)
    return response
