"""Tax Free on a counter sale (plan-023): add a record, move its state (staff and owner), and the
owner's monthly list for the commercialista (plan-025: viewer, PDF, Excel).

Thin: the forms parse, `apps.orders.services.tax_free` decides. Every write answers 303 back to the
order's Tax Free card (a refusal, a stale page included, is a message on the fresh card; a role
error is a 403)."""

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core.xlsx_export import workbook_bytes
from apps.orders.errors import OrderError, StaleOrder, ValidationFailed
from apps.orders.services import tax_free
from apps.portal.reports.http import (
    doc_response,
    no_store,
    pdf_response,
    render_doc_html,
    safe_filename,
    viewer_context,
    xlsx_response,
)
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from . import present, reports
from .forms_tax_free import TaxFreeAddForm, TaxFreeStateForm
from .views import detail_url, fail, order_id_of, see_other

ANCHOR = "taxfree"
DOC = "portal/reports/docs/tax_free.html"


def _form_errors(
    request: HttpRequest, form: TaxFreeAddForm | TaxFreeStateForm, *, named: bool = False
) -> None:
    for name, errors in form.errors.items():
        label = form.fields[name].label if named and name in form.fields else None
        for text in errors:
            messages.error(request, f"{label}: {text}" if label else str(text))


@require_role(*PORTAL_ROLES)
@require_POST
def order_tax_free_add(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)
    back = see_other(detail_url(number, ANCHOR))
    form = TaxFreeAddForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form, named=True)
        return back
    data = form.cleaned_data
    try:
        result = tax_free.add_tax_free(
            order_id,
            actor=present.current_user(request),
            operator=data["operator"],
            operator_other=data["operator_other"],
            form_number=data["form_number"],
            reason_choice=data["reason_choice"],
        )
    except ValidationFailed as exc:
        for items in exc.errors.values():
            for text in items:
                messages.error(request, translate(text))
        return back
    except OrderError as exc:
        fail(request, exc)
        return back
    messages.success(
        request, _("Tax Free record added.") if result.created else _("This record already exists.")
    )
    return back


@require_role(*PORTAL_ROLES)
@require_POST
def order_tax_free_state(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)
    back = see_other(detail_url(number, ANCHOR))
    form = TaxFreeStateForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form)
        return back
    data = form.cleaned_data
    try:
        tax_free.set_tax_free_state(
            order_id,
            actor=present.current_user(request),
            record_id=data["record_id"],
            to_state=data["to_state"],
            expected_state=data["expected_state"],
            reason=data["reason"],
        )
    except StaleOrder as exc:
        fail(request, exc)  # the card they land on shows the fresh state
        return back
    except ValidationFailed as exc:
        for items in exc.errors.values():
            for text in items:
                messages.error(request, translate(text))
        return back
    except OrderError as exc:
        fail(request, exc)
        return back
    messages.success(request, _("Tax Free state saved."))
    return back


# --- the monthly list (owner) ------------------------------------------------------------------
def _month(request: HttpRequest) -> tuple[int, int]:
    """`?month=YYYY-MM`; missing, bad or impossible is this month."""
    return reports.parse_month(request.GET.get("month", ""))


def _with_month(name: str, year: int, month: int) -> str:
    return f"{reverse(f'portal:{name}')}?month={year}-{month:02d}"


@require_role(Role.OWNER)
@require_GET
def tax_free_report(request: HttpRequest) -> HttpResponse:
    year, month = _month(request)
    nav = reports.month_nav(year, month, timezone.localdate())
    context = viewer_context(
        kind=_("Tax Free list"),
        ref=nav["label"],
        doc_url=_with_month("tax_free_doc", year, month),
        pdf_url=_with_month("tax_free_pdf", year, month),
        xlsx_url=_with_month("tax_free_xlsx", year, month),
        back_url=reverse("portal:orders") + "?ch=store",
        back_label=_("Back to the orders"),
    )
    context["months"] = nav
    return no_store(render(request, "portal/orders/tax_free_report.html", context))


@require_role(Role.OWNER)
@require_GET
def tax_free_doc(request: HttpRequest) -> HttpResponse:
    return doc_response(render_doc_html(DOC, reports.tax_free_data(*_month(request))))


@require_role(Role.OWNER)
@require_GET
def tax_free_pdf(request: HttpRequest) -> HttpResponse:
    year, month = _month(request)

    def build() -> str:
        return render_doc_html(DOC, reports.tax_free_data(year, month, limit=reports.PDF_MAX_ROWS))

    return pdf_response(
        request,
        build,
        filename=safe_filename("tax-free", f"{year}-{month:02d}", ext="pdf"),
        back_url=_with_month("tax_free_report", year, month),
    )


@require_role(Role.OWNER)
@require_GET
def tax_free_xlsx(request: HttpRequest) -> HttpResponse:
    data = reports.tax_free_data(*_month(request))
    return xlsx_response(
        workbook_bytes([reports.tax_free_sheet(data)], title=f"Tax Free {data['month']}"),
        filename=safe_filename("tax-free", data["month"], ext="xlsx"),
    )
