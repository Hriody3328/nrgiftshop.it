"""Pay a supplier once for several purchases, and void such a payment (plan-020).

Owner only (D3: the page shows the money of every purchase of the supplier). Thin: the forms
check shape, `apps.stock.services.supplier_payments` owns the rules and the locks.

The posted rows (see `forms.read_pay_rows`): every listed purchase posts `purchase[]`, `amount[]`
and `due_seen[]` (same length, same order), the checkbox `tick[]` carries the ids of the ticked
ones. A stale due (`due_seen` no longer what is owed) answers 409 and draws the page again with
FRESH dues, keeping the ticks and typed amounts where they still fit; it never re-spreads.
"""

from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core.templatetags.shop_format import money
from apps.portal.orders.views import protect
from apps.stock import rules
from apps.stock.errors import (
    DuplicateEntryError,
    PermissionDeniedError,
    StaleEditError,
    StockError,
    ValidationFailed,
)
from apps.stock.models import (
    DUE_STATES,
    PayState,
    Supplier,
    SupplierPayment,
    SupplierPayMethod,
    SupplierPayOrigin,
)
from apps.stock.selectors import purchases as purchase_selectors
from apps.stock.selectors import supplier_payments as selectors
from apps.stock.services.supplier_payments import Allocation, pay_supplier, void_supplier_payment

from . import texts
from .forms import PaymentVoidForm, PayRow, SupplierPayForm, read_pay_rows, today
from .present import current_user
from .views_purchases import _detail_url, _fields_errors, _status_for

_INCOMPLETE = "The form is incomplete. Reload the page and try again."
_CENT = Decimal("0.01")
_PAYABLE = (*DUE_STATES, PayState.UNTRACKED)


def _supplier_or_404(supplier_id: int) -> dict[str, Any]:
    row = Supplier.objects.filter(pk=supplier_id).values("id", "name", "active").first()
    if row is None:
        raise Http404("No such supplier")
    return row


def _supplier_url(supplier_id: int) -> str:
    return reverse("portal:supplier_edit", kwargs={"supplier_id": supplier_id})


def _translated(errors: dict[str, list[str]]) -> dict[str, list[str]]:
    return {k: [texts.translate(m) for m in v] for k, v in errors.items()}


def _banner(exc: StockError) -> list[str]:
    return [texts.translate(r) for r in exc.reasons] or [_("Something went wrong.")]


def _from_purchase(supplier_id: int, raw: Any) -> int | None:
    """The purchase page to go back to: only a purchase of THIS supplier counts."""
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return None
    header = purchase_selectors.purchase_detail(number) if number > 0 else None
    return number if header is not None and header["supplier_id"] == supplier_id else None


def _back_url(supplier_id: int, from_purchase: int | None) -> str:
    return _detail_url(from_purchase) if from_purchase else _supplier_url(supplier_id)


def _cents(value: Decimal) -> int:
    return int((value / _CENT).to_integral_value())


def _row(r: dict[str, Any], *, ticked: bool = False, part: str = "", error: str = "") -> dict:
    return {
        **r,
        "due_cents": _cents(r["due"]),
        "seen": f"{r['due']:.2f}",
        "ticked": ticked and not r["bill_total_missing"],
        "part": part,
        "error": error,
    }


def _default_rows(
    due: list[dict[str, Any]], only: int | None
) -> tuple[Decimal | None, list[dict[str, Any]]]:
    """The first draw. Opened from the supplier page: every purchase listed, the amount empty and
    nothing ticked (the owner types the amount or ticks; no payment of everything by accident).
    Opened from a purchase (`only`): just that purchase ticked at its full due and the amount
    equal to it. Excl.-IVA purchases with no bill total cannot be paid yet."""
    if only is None:
        return None, [_row(r) for r in due]
    eligible = [r for r in due if not r["bill_total_missing"] and (only is None or r["id"] == only)]
    total = sum((r["due"] for r in eligible), Decimal("0.00"))
    shares = rules.spread_oldest_first(total, [r["due"] for r in eligible])
    parts = {r["id"]: share for r, share in zip(eligible, shares, strict=True) if share > 0}
    rows = [
        _row(r, ticked=True, part=f"{parts[r['id']]:.2f}") if r["id"] in parts else _row(r)
        for r in due
    ]
    return (total or None), rows


def _kept_rows(due: list[dict[str, Any]], posted: dict[int, PayRow]) -> list[dict[str, Any]]:
    """Fresh dues with the user's ticks and typed amounts, where they still fit. A typed amount
    above the fresh due is cut to it; a purchase that is no longer listed is gone. Never a new
    spread."""
    rows = []
    for r in due:
        mine = posted.get(r["id"])
        if mine is not None and not mine.ticked and mine.error and not r["bill_total_missing"]:
            rows.append(_row(r, part=mine.text, error=mine.error))  # an amount with no tick
            continue
        if mine is None or not mine.ticked or r["bill_total_missing"]:
            rows.append(_row(r))
            continue
        part = mine.amount if mine.amount is not None and mine.amount > 0 else None
        if part is not None and part > r["due"]:
            part = r["due"]
        rows.append(
            _row(r, ticked=True, part=f"{part:.2f}" if part else mine.text, error=mine.error)
        )
    return rows


def _listed_due(due: list[dict[str, Any]]) -> Decimal:
    return sum((r["due"] for r in due if not r["bill_total_missing"]), Decimal("0.00"))


def _stale(due: list[dict[str, Any]], posted: dict[int, PayRow]) -> bool:
    """A ticked purchase whose due is not what the page showed (or that is gone)."""
    fresh = {r["id"]: r["due"] for r in due}
    return any(p.ticked and fresh.get(p.purchase_id) != p.due_seen for p in posted.values())


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def supplier_pay(request: HttpRequest, supplier_id: int) -> HttpResponse:
    user = current_user(request)
    supplier = _supplier_or_404(supplier_id)
    template = "portal/suppliers/pay.html"

    def reply(
        form: SupplierPayForm,
        rows: list[dict[str, Any]],
        due: selectors.DuePurchases,
        status: int = 200,
        **extra: Any,
    ) -> HttpResponse:
        from_purchase = _from_purchase(supplier_id, form["from_purchase"].value())
        ctx = {
            "supplier": supplier,
            "rows": rows,
            "more": due.more,
            "limit": selectors.DUE_LIST_LIMIT,
            "due_total": selectors.supplier_due_with_cost(supplier_id),
            "credit": selectors.supplier_credit_with_cost(supplier_id),
            "form": form,
            "action": reverse("portal:supplier_pay", kwargs={"supplier_id": supplier_id}),
            "back_url": _back_url(supplier_id, from_purchase),
            "error_lines": [],
            "stale": False,
            # a typed form, or a pre-ticked purchase, is a hand choice: retyping the amount must
            # not re-spread it (the "Spread again" button does)
            "keep": form.is_bound or from_purchase is not None,
            **extra,
        }
        return protect(render(request, template, ctx, status=status))  # money: never cached

    due = selectors.due_purchases_with_cost(supplier_id)
    if request.method != "POST":
        only = _from_purchase(supplier_id, request.GET.get("purchase"))
        if only is not None and only not in {r["id"] for r in due.rows}:
            return _unlisted(request, only)
        amount, rows = _default_rows(due.rows, only)
        form = SupplierPayForm(
            initial={
                "entry_key": uuid4(),
                "amount": amount,
                "pay_method": SupplierPayMethod.CASH,
                "paid_on": today(),
                "from_purchase": only,
            }
        )
        return reply(form, rows, due)

    form = SupplierPayForm(request.POST)
    parsed = read_pay_rows(request.POST)
    if parsed is None:  # a crafted or broken post: nothing to keep
        form.add_error(None, texts.translate(_INCOMPLETE))
        return reply(form, [_row(r) for r in due.rows], due, 422)
    posted = {p.purchase_id: p for p in parsed}
    kept = _kept_rows(due.rows, posted)
    valid = form.is_valid()
    if valid and due.more and form.cleaned_data["amount"] > _listed_due(due.rows):
        # the extra would become credit while the hidden newer purchases stay due (AC2)
        form.add_error("amount", _("Only the listed purchases can be paid: pay these first."))
        valid = False
    if not valid or any(p.error for p in parsed):
        if _stale(due.rows, posted):
            return reply(form, kept, due, 409, stale=True, error_lines=[_stale_text()])
        return reply(form, kept, due, 422)
    data = form.cleaned_data
    try:
        header, created = pay_supplier(
            supplier_id,
            actor=user,
            entry_key=data["entry_key"],
            paid_on=data["paid_on"],
            method=data["pay_method"],
            amount=data["amount"],
            reference=data["reference"],
            allocations=[
                Allocation(p.purchase_id, p.amount, p.due_seen)
                for p in parsed
                if p.ticked and p.amount is not None
            ],
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except Supplier.DoesNotExist as exc:
        raise Http404("No such supplier") from exc
    except ValidationFailed as exc:
        errors = {("pay_method" if k == "method" else k): v for k, v in exc.errors.items()}
        lines = _fields_errors(form, _translated(errors))
        return reply(form, kept, due, 422, error_lines=lines)
    except StaleEditError as exc:
        fresh = selectors.due_purchases_with_cost(supplier_id)  # the page shows what is owed now
        return reply(
            form, _kept_rows(fresh.rows, posted), fresh, 409, stale=True, error_lines=_banner(exc)
        )
    except DuplicateEntryError as exc:
        form.data = form.data.copy()
        form.data["entry_key"] = str(uuid4())  # type: ignore[index]
        return reply(form, kept, due, 409, error_lines=_banner(exc))
    except StockError as exc:
        return reply(form, kept, due, _status_for(exc), error_lines=_banner(exc))
    if created:
        placed = sum((p.amount or Decimal(0) for p in parsed if p.ticked), Decimal(0))
        credit = header.amount - placed
        if credit > 0:
            text = _("Payment saved. %(credit)s is kept as credit.") % {"credit": money(credit)}
        else:
            text = _("Payment saved.")
        messages.success(request, text)
    else:
        messages.info(request, _("Already saved."))
    return redirect(_back_url(supplier_id, _from_purchase(supplier_id, data.get("from_purchase"))))


def _unlisted(request: HttpRequest, purchase_id: int) -> HttpResponse:
    """The purchase asked for is not on the list (untracked, beyond the listed oldest ones, or
    nothing due): pay it on its own page when something can be paid, else say so."""
    header = purchase_selectors.purchase_detail(purchase_id)
    if header is not None and header["voided_at"] is None and header["pay_state"] in _PAYABLE:
        return redirect("portal:purchase_pay", purchase_id=purchase_id)
    messages.info(request, _("Nothing is due on this purchase."))
    return redirect(_detail_url(purchase_id))


def _stale_text() -> str:
    return texts.translate("The amounts changed since you opened this.")


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def supplier_payment_void(request: HttpRequest, supplier_id: int, payment_id: int) -> HttpResponse:
    user = current_user(request)
    supplier = _supplier_or_404(supplier_id)
    payment = selectors.supplier_payment_with_cost(supplier_id, payment_id)
    if payment is None:
        raise Http404("No such payment")
    back = f"{_supplier_url(supplier_id)}#payments"
    if payment["origin"] == SupplierPayOrigin.RETURN and payment["return_id"]:
        # the credit of a purchase return is voided with the return, never as a payment
        return redirect("portal:purchase_return_void", return_id=payment["return_id"])
    if payment["voided_at"] is not None:
        messages.info(request, _("Already voided."))
        return redirect(back)
    template = "portal/suppliers/payment_void.html"

    def reply(form: PaymentVoidForm, status: int = 200, **extra: Any) -> HttpResponse:
        ctx = {
            "supplier": supplier,
            "payment": payment,
            "form": form,
            "action": reverse(
                "portal:supplier_payment_void",
                kwargs={"supplier_id": supplier_id, "payment_id": payment_id},
            ),
            "back_url": back,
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
        result = void_supplier_payment(payment_id, actor=user, reason=form.cleaned_data["reason"])
    except SupplierPayment.DoesNotExist as exc:
        raise Http404("No such payment") from exc
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        return reply(form, 422, error_lines=_fields_errors(form, _translated(exc.errors)))
    except StockError as exc:
        return reply(form, _status_for(exc), error_lines=_banner(exc))
    if not result.voided:
        messages.info(request, _("Already voided."))
    elif result.reopened:
        n = len(result.reopened)
        messages.success(
            request,
            ngettext(
                "Payment voided. %(n)d purchase is due again.",
                "Payment voided. %(n)d purchases are due again.",
                n,
            )
            % {"n": n},
        )
    else:
        messages.success(request, _("Payment voided."))
    return redirect(back)
