"""Packing slip and receipt (plan-025): the viewer page, the frameable document, the PDF and the
Excel file of each. Thin: `reports` builds one dict per report, `portal.reports.http` answers."""

from collections.abc import Callable
from typing import Any

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from apps.accounts.permissions import require_role
from apps.core.xlsx_export import Sheet, workbook_bytes
from apps.orders.models import Order
from apps.portal.reports.http import (
    doc_response,
    no_store,
    pdf_response,
    render_doc_html,
    safe_filename,
    viewer_context,
    xlsx_response,
)
from apps.portal.views import PORTAL_ROLES

from . import present, reports, ticket
from .views import detail_url

SLIP_DOC = "portal/reports/docs/slip.html"
RECEIPT_DOC = "portal/reports/docs/receipt.html"


def _found(data: dict[str, Any] | None) -> dict[str, Any]:
    if data is None:
        raise Http404("No such order")
    return data


def _viewer(request: HttpRequest, number: str, name: str, kind: str) -> HttpResponse:
    # an unknown order, or a sale whose goods were never given, is a 404 here too, not an error
    # inside the frame
    if present.never_delivered(get_object_or_404(Order, number=number)):
        raise Http404("No such document")
    kwargs = {"number": number}
    context = viewer_context(
        kind=kind,
        ref=number,
        doc_url=reverse(f"portal:{name}_doc", kwargs=kwargs),
        pdf_url=reverse(f"portal:{name}_pdf", kwargs=kwargs),
        xlsx_url=reverse(f"portal:{name}_xlsx", kwargs=kwargs),
        back_url=detail_url(number),
        back_label=_("Back to the order"),
    )
    return no_store(render(request, "portal/reports/viewer.html", context))


def _pdf(
    request: HttpRequest, build: Callable[[], str], number: str, name: str, prefix: str
) -> HttpResponse:
    return pdf_response(
        request,
        build,
        filename=safe_filename(prefix, number, ext="pdf"),
        back_url=reverse(f"portal:{name}", kwargs={"number": number}),
    )


def _xlsx(sheet: Sheet, number: str, prefix: str, title: str) -> HttpResponse:
    return xlsx_response(
        workbook_bytes([sheet], title=f"{title} {number}"),
        filename=safe_filename(prefix, number, ext="xlsx"),
    )


# --- packing slip ------------------------------------------------------------------------------
def _slip_html(number: str) -> str:
    return render_doc_html(SLIP_DOC, _found(reports.slip_data(number)))


@require_role(*PORTAL_ROLES)
@require_GET
def order_slip(request: HttpRequest, number: str) -> HttpResponse:
    return _viewer(request, number, "order_slip", _("Packing slip"))


@require_role(*PORTAL_ROLES)
@require_GET
def order_slip_doc(request: HttpRequest, number: str) -> HttpResponse:
    return doc_response(_slip_html(number))


@require_role(*PORTAL_ROLES)
@require_GET
def order_slip_pdf(request: HttpRequest, number: str) -> HttpResponse:
    return _pdf(request, lambda: _slip_html(number), number, "order_slip", "packing-slip")


@require_role(*PORTAL_ROLES)
@require_GET
def order_slip_xlsx(request: HttpRequest, number: str) -> HttpResponse:
    data = _found(reports.slip_data(number))
    return _xlsx(reports.slip_sheet(data), number, "packing-slip", _("Packing slip"))


# --- the 80 mm till ticket (owner 2026-12-29) ---------------------------------------------------
TICKET_DOC = "portal/reports/docs/ticket.html"


def _ticket(request: HttpRequest, number: str) -> dict[str, Any]:
    """The ticket in `?lang=it|en` (anything else: Italian)."""
    lang = ticket.ticket_lang(request.GET.get("lang"))
    return _found(ticket.ticket_data(number, lang=lang, owner=present.is_owner(request)))


@require_role(*PORTAL_ROLES)
@require_GET
def order_ticket(request: HttpRequest, number: str) -> HttpResponse:
    """The viewer of the ticket for a small POS printer: preview, Print, PDF, and IT / EN."""
    data = _ticket(request, number)
    link = ticket.ticket_report(number, data["lang"])
    context = viewer_context(
        kind=_("Ticket"),
        ref=number,
        doc_url=link["doc_url"],
        pdf_url=link["pdf_url"],
        xlsx_url="",
        back_url=detail_url(number),
        back_label=_("Back to the order"),
    )
    context["langs"] = [
        (code, short, name, f"?lang={code}", code == data["lang"])
        for code, short, name in ticket.LANGS
    ]
    return no_store(render(request, "portal/reports/ticket_viewer.html", context))


@require_role(*PORTAL_ROLES)
@require_GET
def order_ticket_doc(request: HttpRequest, number: str) -> HttpResponse:
    return doc_response(render_doc_html(TICKET_DOC, _ticket(request, number)))


@require_role(*PORTAL_ROLES)
@require_GET
def order_ticket_pdf(request: HttpRequest, number: str) -> HttpResponse:
    def build() -> str:
        data = _ticket(request, number)
        return render_doc_html(TICKET_DOC, {**data, "pdf_height": ticket.pdf_height_mm(data)})

    return _pdf(request, build, number, "order_ticket", "ticket")


# --- receipt -----------------------------------------------------------------------------------
def _receipt(request: HttpRequest, number: str) -> dict[str, Any]:
    return _found(reports.receipt_data(number, owner=present.is_owner(request)))


@require_role(*PORTAL_ROLES)
@require_GET
def order_receipt(request: HttpRequest, number: str) -> HttpResponse:
    return _viewer(request, number, "order_receipt", _("Receipt"))


@require_role(*PORTAL_ROLES)
@require_GET
def order_receipt_doc(request: HttpRequest, number: str) -> HttpResponse:
    return doc_response(render_doc_html(RECEIPT_DOC, _receipt(request, number)))


@require_role(*PORTAL_ROLES)
@require_GET
def order_receipt_pdf(request: HttpRequest, number: str) -> HttpResponse:
    def build() -> str:
        return render_doc_html(RECEIPT_DOC, _receipt(request, number))

    return _pdf(request, build, number, "order_receipt", "receipt")


@require_role(*PORTAL_ROLES)
@require_GET
def order_receipt_xlsx(request: HttpRequest, number: str) -> HttpResponse:
    data = _receipt(request, number)
    return _xlsx(reports.receipt_sheet(data), number, "receipt", _("Receipt"))
