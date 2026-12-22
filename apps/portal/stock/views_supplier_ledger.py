"""The supplier ledger (plan-020 v3 B): purchases and payments of one supplier with a running
balance, its CSV download and the supplier picker under Reports. Owner only: it is all money (D3).

Thin: `selectors.supplier_ledger` owns the numbers; this module reads the filters, turns the rows
into display data and picks the template. The CSV is the Italian Excel flavour of
`apps.core.csv_export`: `;`, decimal comma, BOM; amounts are numbers in their own columns and
only text cells are guarded against formulas.
"""

import io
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
from apps.core import csv_export
from apps.portal.orders.views import protect
from apps.stock.models import Supplier, SupplierPayMethod
from apps.stock.selectors import supplier_ledger as selectors
from apps.stock.selectors import suppliers as supplier_selectors

from .forms import clean_q, int_or_none
from .pager import numbered_pager, paginate, query_string
from .present import current_user

_DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y"]
_METHODS = dict(SupplierPayMethod.choices)
_ALL_ROWS = 1_000_000  # the CSV is the whole range, never one page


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


def _present(row: selectors.LedgerRow) -> dict[str, Any]:
    method = _METHODS.get(row.method, row.method)
    return {
        "r": row,
        "method": str(method) if method else "",
        "bal_abs": abs(row.balance),
        "bal_credit": row.balance < 0,
        "overpaid": row.origin == "overpaid",
    }


@require_role(Role.OWNER)
@require_GET
def supplier_ledger(request: HttpRequest, supplier_id: int) -> HttpResponse:
    supplier = _supplier_or_404(supplier_id)
    form, date_from, date_to, voided = _filters(request)
    page_number = int_or_none(request.GET.get("page")) or 1
    ledger = selectors.ledger_with_cost(
        supplier_id,
        date_from=date_from,
        date_to=date_to,
        page=page_number,
        show_voided=voided,
        per_page=selectors.PER_PAGE,
    )
    url = reverse("portal:supplier_ledger", kwargs={"supplier_id": supplier_id})
    base = {
        "from": date_from.isoformat() if date_from else "",
        "to": date_to.isoformat() if date_to else "",
        "voided": "1" if voided else "",
    }

    def link(number: int | None) -> str:
        return f"{url}?{query_string(base, page=number)}"

    page = Paginator(range(ledger.row_count), selectors.PER_PAGE).get_page(ledger.page)
    context = {
        "supplier": supplier,
        "form": form,
        "ledger": ledger,
        "rows": [_present(r) for r in ledger.rows],
        "pager": numbered_pager(page, link, key="", per_page=selectors.PER_PAGE, next_url=url),
        "date_from": date_from,
        "date_to": date_to,
        "voided": voided,
        "opening_abs": abs(ledger.opening),
        "closing_abs": abs(ledger.closing),
        "ledger_url": url,
        "csv_url": f"{reverse('portal:supplier_ledger_csv', kwargs={'supplier_id': supplier_id})}"
        f"?{query_string(base)}",
        "back_url": reverse("portal:supplier_edit", kwargs={"supplier_id": supplier_id}),
        "has_filters": bool(date_from or date_to or voided),
    }
    return protect(render(request, "portal/suppliers/ledger.html", context))


def _csv_type(row: selectors.LedgerRow, method: str) -> str:
    if row.kind == "purchase":
        label = _("Purchase")
    elif row.src == "header" and row.origin == "overpaid":
        label = _("Credit (overpaid purchase)")
    else:
        label = _("Payment")
    if method and row.kind == "payment":
        label = f"{label} ({method})"
    return f"{label} ({_('voided')})" if row.voided else label


def _csv_ref(row: selectors.LedgerRow) -> str:
    if row.kind == "purchase":
        return row.number or ""
    if row.src == "single":
        return f"{row.number} · {row.reference}" if row.reference else (row.number or "")
    return row.reference  # the method is already in the Type column


def _slash(day: date) -> str:
    return day.strftime("%d/%m/%Y")


@require_role(Role.OWNER)
@require_GET
def supplier_ledger_csv(request: HttpRequest, supplier_id: int) -> HttpResponse:
    _supplier_or_404(supplier_id)
    _form, date_from, date_to, voided = _filters(request)
    ledger = selectors.ledger_with_cost(
        supplier_id, date_from=date_from, date_to=date_to, show_voided=voided, per_page=_ALL_ROWS
    )
    buffer = io.StringIO(newline="")
    out = csv_export.writer(buffer)
    out.writerow(
        [
            _("Date"),
            _("Type"),
            _("No. / Ref"),
            _("Invoice no."),
            _("Purchase"),
            _("Payment"),
            _("Balance"),
        ]
    )
    if date_from:
        out.writerow([_slash(date_from), _("Opening balance"), "", "", None, None, ledger.opening])
    for row in ledger.rows:
        method = str(_METHODS.get(row.method, row.method) or "")
        out.writerow(
            [
                _slash(row.date),
                _csv_type(row, method),
                _csv_ref(row),
                row.invoice_ref,
                row.debit if row.kind == "purchase" else None,
                row.credit if row.kind == "payment" else None,
                row.balance,
            ]
        )
    out.writerow(
        ["", _("Total"), "", "", ledger.total_purchases, ledger.total_paid, ledger.closing]
    )
    response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
    stamp = timezone.localdate().strftime("%Y%m%d")
    response["Content-Disposition"] = (
        f'attachment; filename="supplier-ledger-{supplier_id}-{stamp}.csv"'
    )
    return protect(response, form=False)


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
