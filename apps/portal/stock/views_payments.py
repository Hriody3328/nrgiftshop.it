"""Supplier payments of a purchase: pay (part of) the due later, void a payment (plan-018).

Thin: the forms check shape, `apps.stock.services.purchase_payments` owns the rules and the lock.
Who may: the people inside the edit window (the owner, or the author for 24 h), who are the
people who see the amounts (D3). The amounts are put on a page only after that check passed at
the moment the page is drawn, so a window that closes between GET and POST shows no money (S2).
"""

from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.accounts.permissions import require_role
from apps.portal.orders.views import protect
from apps.stock.errors import (
    DuplicateEntryError,
    PermissionDeniedError,
    StockError,
    ValidationFailed,
)
from apps.stock.models import (
    CASH_PAY_METHODS,
    PurchasePayment,
    SupplierPayMethod,
    SupplierPayOrigin,
)
from apps.stock.selectors import purchases as selectors
from apps.stock.selectors import supplier_payments as credit_selectors
from apps.stock.services.purchase_payments import add_payment, void_payment

from . import texts
from .forms import PaymentForm, PaymentVoidForm, today
from .present import current_user, is_owner
from .views_purchases import (
    PORTAL_ROLES,
    _banner,
    _closed,
    _detail_url,
    _fields_errors,
    _header_or_404,
    _may_edit,
    _may_see_costs,
    _status_for,
)


def _gate(request: HttpRequest, header: dict[str, Any]) -> HttpResponse | None:
    """A voided purchase goes back to its page; outside the window is the 403 page."""
    if header["voided_at"] is not None:
        messages.error(request, _("This purchase was voided."))
        return redirect(_detail_url(header["id"]))
    if not _may_edit(header, current_user(request)):
        return _closed(request, header)
    return None


def _translated(errors: dict[str, list[str]]) -> dict[str, list[str]]:
    return {k: [texts.translate(m) for m in v] for k, v in errors.items()}


def _last_method(purchase_id: int) -> str:
    """The method of the last live CASH payment (return credit is no way to pay: skipped)."""
    rows = [
        p
        for p in selectors.payments_with_cost(purchase_id)
        if p["voided_at"] is None and p["method"] in CASH_PAY_METHODS
    ]
    return rows[-1]["method"] if rows else SupplierPayMethod.CASH


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def purchase_pay(request: HttpRequest, purchase_id: int) -> HttpResponse:
    user = current_user(request)
    header = _header_or_404(purchase_id)
    if (gate := _gate(request, header)) is not None:
        return gate
    detail = _detail_url(purchase_id)
    pay = selectors.pay_summary_with_cost([purchase_id])[purchase_id]
    if not header["rates_include_vat"] and pay["bill_total"] is None:
        messages.error(
            request, _("Set the bill total first: the rates of this purchase exclude IVA.")
        )
        return redirect(reverse("portal:purchase_edit", kwargs={"purchase_id": purchase_id}))
    template = "portal/purchases/pay.html"

    def reply(form: PaymentForm, status: int = 200, **extra: Any) -> HttpResponse:
        if not _may_see_costs(header, user):  # the window closed while the form was open
            return _closed(request, header)
        ctx = {
            "p": header,
            "pay": selectors.pay_summary_with_cost([purchase_id])[purchase_id],
            "form": form,
            "action": reverse("portal:purchase_pay", kwargs={"purchase_id": purchase_id}),
            "back_url": detail,
            "error_lines": [],
            **extra,
        }
        return protect(render(request, template, ctx, status=status))  # money: never cached

    if request.method != "POST":
        if pay["due"] <= 0:
            messages.info(request, _("Nothing is due on this purchase."))
            return redirect(detail)
        return reply(
            PaymentForm(
                initial={
                    "entry_key": uuid4(),
                    "amount": pay["due"],
                    "pay_method": _last_method(purchase_id),
                    "paid_on": today(),
                }
            )
        )

    form = PaymentForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    data = form.cleaned_data
    try:
        created = add_payment(
            purchase_id,
            actor=user,
            entry_key=data["entry_key"],
            paid_on=data["paid_on"],
            method=data["pay_method"],
            amount=data["amount"],
            reference=data["reference"],
        )[1]
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        errors = {("pay_method" if k == "method" else k): v for k, v in exc.errors.items()}
        return reply(form, 422, error_lines=_fields_errors(form, _translated(errors)))
    except DuplicateEntryError as exc:
        form.data = form.data.copy()
        form.data["entry_key"] = str(uuid4())  # type: ignore[index]
        return reply(form, 409, error_lines=_banner(exc))
    except StockError as exc:
        return reply(form, _status_for(exc), error_lines=_banner(exc))
    if created:
        messages.success(request, _("Payment saved."))
    else:
        messages.info(request, _("Already saved."))
    return redirect(detail)


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def payment_void(request: HttpRequest, purchase_id: int, payment_id: int) -> HttpResponse:
    user = current_user(request)
    header = _header_or_404(purchase_id)
    if (gate := _gate(request, header)) is not None:
        return gate
    detail = _detail_url(purchase_id)
    # by purchase AND id: a payment of another purchase is never shown through this one
    payment = selectors.payment_with_cost(purchase_id, payment_id)
    if payment is None:
        raise Http404("No such payment")
    if payment["voided_at"] is not None:
        messages.info(request, _("Already voided."))
        return redirect(detail)
    if payment["supplier_payment_id"] is not None:
        # a part of a supplier payment (or of a return's credit) is never voided from here: the
        # owner is sent to the whole payment's page, staff are told and never see the reference
        if not is_owner(request):
            messages.info(request, _("Part of a supplier payment."))
            return redirect(detail)
        part = next(
            (
                a
                for a in credit_selectors.purchase_allocations_with_cost(purchase_id)
                if a["payment_id"] == payment_id
            ),
            None,
        )
        if part is None:
            raise Http404("No such payment")
        if part["origin"] == SupplierPayOrigin.RETURN and part["return_id"]:
            return redirect("portal:purchase_return_void", return_id=part["return_id"])
        return redirect(
            "portal:supplier_payment_void",
            supplier_id=part["supplier_id"],
            payment_id=part["supplier_payment_id"],
        )
    template = "portal/purchases/payment_void.html"

    def reply(form: PaymentVoidForm, status: int = 200, **extra: Any) -> HttpResponse:
        if not _may_see_costs(header, user):
            return _closed(request, header)
        ctx = {
            "p": header,
            "payment": payment,
            "form": form,
            "action": reverse(
                "portal:payment_void",
                kwargs={"purchase_id": purchase_id, "payment_id": payment_id},
            ),
            "back_url": detail,
            "error_lines": [],
            **extra,
        }
        return protect(render(request, template, ctx, status=status))  # money: never cached

    if request.method != "POST":
        return reply(PaymentVoidForm())
    form = PaymentVoidForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    try:
        voided = void_payment(
            purchase_id, payment_id, actor=user, reason=form.cleaned_data["reason"]
        )[1]
    except PurchasePayment.DoesNotExist as exc:
        raise Http404("No such payment") from exc
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        return reply(form, 422, error_lines=_fields_errors(form, _translated(exc.errors)))
    except StockError as exc:
        return reply(form, _status_for(exc), error_lines=_banner(exc))
    if voided:
        messages.success(request, _("Payment voided."))
    else:
        messages.info(request, _("Already voided."))
    return redirect(detail)
