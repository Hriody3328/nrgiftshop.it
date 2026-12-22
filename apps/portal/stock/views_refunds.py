"""Supplier refunds (plan-021): record cash a supplier paid back, and void it. Owner only: it is
all money (D3). Thin: `RefundForm` checks the shape, `apps.stock.services.refunds` owns the rules
(the cap is the supplier's NET credit, read under the Supplier lock)."""

from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.portal.orders.views import protect
from apps.stock.errors import (
    DuplicateEntryError,
    PermissionDeniedError,
    StockError,
    ValidationFailed,
)
from apps.stock.models import Supplier, SupplierPayMethod, SupplierRefund
from apps.stock.selectors import supplier_payments as selectors
from apps.stock.services.refunds import add_refund, void_refund

from . import texts
from .forms import PaymentVoidForm, RefundForm, today
from .present import current_user
from .views_purchases import _fields_errors, _status_for


def _supplier_or_404(supplier_id: int) -> dict[str, Any]:
    row = Supplier.objects.filter(pk=supplier_id).values("id", "name", "active").first()
    if row is None:
        raise Http404("No such supplier")
    return row


def _back(supplier_id: int) -> str:
    return f"{reverse('portal:supplier_edit', kwargs={'supplier_id': supplier_id})}#payments"


def _translated(errors: dict[str, list[str]]) -> dict[str, list[str]]:
    return {k: [texts.translate(m) for m in v] for k, v in errors.items()}


def _banner(exc: StockError) -> list[str]:
    return [texts.translate(r) for r in exc.reasons] or [_("Something went wrong.")]


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def supplier_refund(request: HttpRequest, supplier_id: int) -> HttpResponse:
    user = current_user(request)
    supplier = _supplier_or_404(supplier_id)
    template = "portal/suppliers/refund.html"
    back = _back(supplier_id)

    def reply(form: RefundForm, status: int = 200, **extra: Any) -> HttpResponse:
        ctx = {
            "supplier": supplier,
            "credit": selectors.supplier_credit_with_cost(supplier_id),
            "form": form,
            "action": reverse("portal:supplier_refund", kwargs={"supplier_id": supplier_id}),
            "back_url": back,
            "error_lines": [],
            **extra,
        }
        return protect(render(request, template, ctx, status=status), form=True)

    if request.method != "POST":
        form = RefundForm(
            initial={
                "entry_key": uuid4(),
                "pay_method": SupplierPayMethod.CASH,
                "paid_on": today(),
            }
        )
        return reply(form)
    form = RefundForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    data = form.cleaned_data
    try:
        _row, created = add_refund(
            supplier_id,
            actor=user,
            entry_key=data["entry_key"],
            paid_on=data["paid_on"],
            method=data["pay_method"],
            amount=data["amount"],
            reference=data["reference"],
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except Supplier.DoesNotExist as exc:
        raise Http404("No such supplier") from exc
    except ValidationFailed as exc:
        errors = {("pay_method" if k == "method" else k): v for k, v in exc.errors.items()}
        lines = _fields_errors(form, _translated(errors))
        return reply(form, 422, error_lines=lines)
    except DuplicateEntryError as exc:
        form.data = form.data.copy()
        form.data["entry_key"] = str(uuid4())  # type: ignore[index]
        return reply(form, 409, error_lines=_banner(exc))
    except StockError as exc:
        return reply(form, _status_for(exc), error_lines=_banner(exc))
    if created:
        messages.success(request, _("Refund saved."))
    else:
        messages.info(request, _("Already saved."))
    return redirect(back)


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def supplier_refund_void(request: HttpRequest, supplier_id: int, refund_id: int) -> HttpResponse:
    user = current_user(request)
    supplier = _supplier_or_404(supplier_id)
    refund = selectors.supplier_refund_with_cost(supplier_id, refund_id)
    if refund is None:  # another supplier's refund is never shown through this supplier
        raise Http404("No such refund")
    back = _back(supplier_id)
    if refund["voided_at"] is not None:
        messages.info(request, _("Already voided."))
        return redirect(back)
    template = "portal/suppliers/refund_void.html"

    def reply(form: PaymentVoidForm, status: int = 200, **extra: Any) -> HttpResponse:
        ctx = {
            "supplier": supplier,
            "refund": refund,
            "form": form,
            "action": reverse(
                "portal:supplier_refund_void",
                kwargs={"supplier_id": supplier_id, "refund_id": refund_id},
            ),
            "back_url": back,
            "error_lines": [],
            **extra,
        }
        return protect(render(request, template, ctx, status=status), form=True)

    if request.method != "POST":
        return reply(PaymentVoidForm())
    form = PaymentVoidForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    try:
        result = void_refund(refund_id, actor=user, reason=form.cleaned_data["reason"])
    except SupplierRefund.DoesNotExist as exc:
        raise Http404("No such refund") from exc
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        return reply(form, 422, error_lines=_fields_errors(form, _translated(exc.errors)))
    except StockError as exc:
        return reply(form, _status_for(exc), error_lines=_banner(exc))
    if result.voided:
        messages.success(request, _("Refund voided."))
    else:
        messages.info(request, _("Already voided."))
    return redirect(back)
