"""Tax Free on a counter sale (plan-023): add a record, move its state (staff and owner), and the
owner's monthly CSV for the commercialista.

Thin: the forms parse, `apps.orders.services.tax_free` decides. Every write answers 303 back to the
order's Tax Free card (a refusal is a message; a role error is a 403; a stale page is a 409
message with the fresh card)."""

import io
import re

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core import csv_export
from apps.orders import portal_selectors as ps
from apps.orders.errors import OrderError, StaleOrder, ValidationFailed
from apps.orders.services import tax_free
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from . import present, texts
from .forms_tax_free import TaxFreeAddForm, TaxFreeStateForm
from .views import detail_url, fail, order_id_of, protect, see_other

ANCHOR = "taxfree"
_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _form_errors(request: HttpRequest, form: TaxFreeAddForm | TaxFreeStateForm) -> None:
    for errors in form.errors.values():
        for text in errors:
            messages.error(request, str(text))


@require_role(*PORTAL_ROLES)
@require_POST
def order_tax_free_add(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)
    back = see_other(detail_url(number, ANCHOR))
    form = TaxFreeAddForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form)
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


def _month_of(raw: str) -> tuple[int, int]:
    match = _MONTH.match((raw or "").strip())
    if match:
        return int(match.group(1)), int(match.group(2))
    today = timezone.localdate()
    return today.year, today.month


def _slash(value: object) -> str:
    return timezone.localtime(value).strftime("%d/%m/%Y") if value else ""  # type: ignore[arg-type]


@require_role(Role.OWNER)
@require_GET
def tax_free_csv(request: HttpRequest) -> HttpResponse:
    """`?month=YYYY-MM` (default: this month). One row per record; the "Now" column is the sale's
    total after credits, so the commercialista sees a sale a credit has shrunk."""
    year, month = _month_of(request.GET.get("month", ""))
    buffer = io.StringIO(newline="")
    out = csv_export.writer(buffer)
    out.writerow(
        [
            _("Date"),
            _("Order"),
            _("Total"),
            _("Total after credits"),
            _("Operator"),
            _("Form number"),
            _("State"),
            _("Validated on"),
        ]
    )
    for row in ps.tax_free_month(year, month):
        out.writerow(
            [
                _slash(row.sale_date),
                row.number,
                row.total,
                row.net_total,
                row.operator,
                row.form_number,
                texts.tax_free_label(row.state),
                _slash(row.validated_at),
            ]
        )
    response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="tax-free-{year}-{month:02d}.csv"'
    return protect(response, form=False)
