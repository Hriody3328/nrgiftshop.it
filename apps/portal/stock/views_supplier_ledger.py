"""The supplier ledger (plan-020 v3 B, plan-021): purchases, payments, purchase returns and refunds
of one supplier with a running balance, shown in the report viewer with PDF and Excel downloads
(plan-025), and the supplier picker under Reports. Owner only: it is all money (D3).

Thin: `selectors.supplier_ledger` owns the numbers, `ledger_report` turns them into the document
and the sheet; this module reads the filters and answers.
"""

from datetime import date
from typing import Any

from django import forms
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core.xlsx_export import workbook_bytes
from apps.portal.orders.views import protect
from apps.portal.reports.http import (
    doc_response,
    pdf_response,
    render_doc_html,
    safe_filename,
    viewer_context,
    xlsx_response,
)
from apps.stock.models import Supplier
from apps.stock.selectors import supplier_ledger as selectors
from apps.stock.selectors import suppliers as supplier_selectors

from .forms import clean_q, int_or_none
from .ledger_report import ledger_data, ledger_pdf_data, ledger_sheet, ledger_xlsx_data
from .pager import numbered_pager, paginate, query_string
from .present import current_user

_DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y"]
_DOC_TEMPLATE = "portal/reports/docs/supplier_ledger.html"


class LedgerFilterForm(forms.Form):
    """`from`, `to` (a date each, ISO or dd/mm/yyyy) and the voided toggle. `from` after `to` is
    an error. A page number is read apart (a bad one is just page 1)."""

    date_from = forms.DateField(required=False, input_formats=_DATE_FORMATS)
    date_to = forms.DateField(required=False, input_formats=_DATE_FORMATS)
    voided = forms.BooleanField(required=False)

    @classmethod
    def from_query(cls, query: Any) -> "LedgerFilterForm":
        return cls(
            {
                "date_from": (query.get("from") or "").strip(),
                "date_to": (query.get("to") or "").strip(),
                "voided": "on" if query.get("voided") == "1" else "",
            }
        )

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", _("The end date is before the start date."))
        return data


def _supplier_or_404(supplier_id: int) -> dict[str, Any]:
    row = Supplier.objects.filter(pk=supplier_id).values("id", "name", "active").first()
    if row is None:
        raise Http404("No such supplier")
    return row


def _filters(request: HttpRequest) -> tuple[LedgerFilterForm, date | None, date | None, bool]:
    """The form and the values that are safe to use (a bad date or a reversed range is dropped)."""
    form = LedgerFilterForm.from_query(request.GET)
    if not form.is_valid():
        return form, None, None, request.GET.get("voided") == "1"
    data = form.cleaned_data
    return form, data["date_from"], data["date_to"], bool(data["voided"])


def _query(date_from: date | None, date_to: date | None, voided: bool) -> dict[str, str]:
    """The validated filters as query parameters (a dropped date is not carried on)."""
    return {
        "from": date_from.isoformat() if date_from else "",
        "to": date_to.isoformat() if date_to else "",
        "voided": "1" if voided else "",
    }


def _url(name: str, supplier_id: int, params: dict[str, str], page: int | None = None) -> str:
    url = reverse(f"portal:{name}", kwargs={"supplier_id": supplier_id})
    query = query_string(params, page=page)
    return f"{url}?{query}" if query else url


def _filename(supplier_id: int, ext: str) -> str:
    stamp = timezone.localdate().strftime("%Y%m%d")
    return safe_filename("supplier-ledger", supplier_id, stamp, ext=ext)


@require_role(Role.OWNER)
@require_GET
def supplier_ledger(request: HttpRequest, supplier_id: int) -> HttpResponse:
    supplier = _supplier_or_404(supplier_id)
    form, date_from, date_to, voided = _filters(request)
    # The rows are in the framed document: the page needs only their count, for the pager.
    count = selectors.ledger_row_count(
        supplier_id, date_from=date_from, date_to=date_to, show_voided=voided
    )
    asked = max(int_or_none(request.GET.get("page")) or 1, 1)
    page = Paginator(range(count), selectors.PER_PAGE).get_page(asked)  # past the end: the last
    url = reverse("portal:supplier_ledger", kwargs={"supplier_id": supplier_id})
    params = _query(date_from, date_to, voided)

    def link(number: int | None) -> str:
        return _url("supplier_ledger", supplier_id, params, number)

    context = viewer_context(
        kind=_("Ledger"),
        ref=supplier["name"],
        doc_url=_url(
            "supplier_ledger_doc",
            supplier_id,
            params,
            page.number if page.number > 1 else None,
        ),
        pdf_url=_url("supplier_ledger_pdf", supplier_id, params),
        xlsx_url=_url("supplier_ledger_xlsx", supplier_id, params),
        back_url=reverse("portal:supplier_edit", kwargs={"supplier_id": supplier_id}),
    ) | {
        "form": form,
        "pages": page.paginator.num_pages,
        "pager": numbered_pager(page, link, key="", per_page=selectors.PER_PAGE, next_url=url),
        "date_from": date_from,
        "date_to": date_to,
        "voided": voided,
        "ledger_url": url,
        "has_filters": bool(date_from or date_to or voided),
    }
    return protect(render(request, "portal/suppliers/ledger.html", context))


@require_role(Role.OWNER)
@require_GET
def supplier_ledger_doc(request: HttpRequest, supplier_id: int) -> HttpResponse:
    supplier = _supplier_or_404(supplier_id)
    _form, date_from, date_to, voided = _filters(request)
    data = ledger_data(
        supplier,
        date_from=date_from,
        date_to=date_to,
        voided=voided,
        page=int_or_none(request.GET.get("page")) or 1,
    )
    return doc_response(render_doc_html(_DOC_TEMPLATE, data))


@require_role(Role.OWNER)
@require_GET
def supplier_ledger_pdf(request: HttpRequest, supplier_id: int) -> HttpResponse:
    supplier = _supplier_or_404(supplier_id)
    _form, date_from, date_to, voided = _filters(request)

    def build() -> str:
        data = ledger_pdf_data(supplier, date_from=date_from, date_to=date_to, voided=voided)
        return render_doc_html(_DOC_TEMPLATE, data)

    return pdf_response(
        request,
        build,
        filename=_filename(supplier_id, "pdf"),
        back_url=_url("supplier_ledger", supplier_id, _query(date_from, date_to, voided)),
    )


@require_role(Role.OWNER)
@require_GET
def supplier_ledger_xlsx(request: HttpRequest, supplier_id: int) -> HttpResponse:
    supplier = _supplier_or_404(supplier_id)
    _form, date_from, date_to, voided = _filters(request)
    data = ledger_xlsx_data(supplier, date_from=date_from, date_to=date_to, voided=voided)
    content = workbook_bytes([ledger_sheet(data)], title=_("Supplier ledger"))
    return xlsx_response(content, filename=_filename(supplier_id, "xlsx"))


@require_role(Role.OWNER)
@require_GET
def supplier_ledger_pick(request: HttpRequest) -> HttpResponse:
    """Reports > Supplier ledger: every supplier, active or not, linking to its ledger."""
    user = current_user(request)
    q = clean_q(request.GET.get("q"))
    qs = supplier_selectors.supplier_list(q=q, include_inactive=True)
    page, per_page = paginate(user, qs, "suppliers", request.GET.get("page"))
    url = reverse("portal:supplier_ledger_pick")
    base = {"q": q}

    def link(number: int | None) -> str:
        return f"{url}?{query_string(base, page=number)}"

    rows = [
        {**r, "ledger_url": reverse("portal:supplier_ledger", kwargs={"supplier_id": r["id"]})}
        for r in page.object_list
    ]
    context = {
        "rows": rows,
        "page": page,
        "pager": numbered_pager(page, link, key="", per_page=per_page, next_url=url),
        "q": q,
        "pick_url": url,
    }
    return protect(render(request, "portal/suppliers/ledger_pick.html", context))
