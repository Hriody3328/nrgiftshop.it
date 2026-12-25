"""The owner's money pages of a return (plan-012 AC6): refund, send again, drop. Owner only, behind
the password, never boosted (D0011).

Thin: `refund_return` / `retry_return_part` (payments) own the rules and the PayPal calls,
`drop_paypal_part` (orders) the exit; a part is done only when the gate has verified it (D0006),
never because a page said so. Both payments services refuse to run inside a transaction, so no view
here may be atomic."""

from decimal import Decimal
from typing import Any
from uuid import uuid4

from allauth.account.decorators import reauthentication_required
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.orders import return_selectors
from apps.orders.errors import OrderError, ValidationFailed
from apps.orders.models import ReturnPartKind, ReturnPartStatus, ReturnRefund, ReturnStatus
from apps.orders.services.returns_refund import drop_paypal_part
from apps.payments import selectors as payment_selectors
from apps.payments.models import RefundStatus
from apps.payments.services.return_refunds import (
    ReturnRefundInput,
    ReturnRefundOutcome,
    refund_return,
    retry_return_part,
)
from apps.portal.orders import formage
from apps.portal.orders import present as order_present
from apps.portal.orders.views import protect, see_other
from apps.portal.stock.texts import translate

from . import forms, present
from .views import banner, render_detail, return_id_of, status_of

REFUND_SCOPE = "return-refund"  # the signed `issued` field (see `formage`: a replayed old POST)
DROP_SCOPE = "return-drop"
RETRY_SCOPE = "return-retry"


def _detail(number: str) -> HttpResponse:
    return see_other(present.url("return_detail", number))


def _refused(request: HttpRequest, number: str, exc: OrderError) -> HttpResponse:
    return render_detail(request, number, status=status_of(exc), error_lines=banner(exc))


def _part_of(number: str, part_id: int) -> ReturnRefund:
    """A PayPal part of this return; 404 for any other id."""
    part = ReturnRefund.objects.filter(
        pk=part_id, customer_return__number=number, kind=ReturnPartKind.PAYPAL
    ).first()
    if part is None:
        raise Http404("No such refund part")
    return part


# --- refund -------------------------------------------------------------------------------------
def _refund_page(
    request: HttpRequest,
    page: return_selectors.ReturnPage,
    *,
    rows: list[payment_selectors.ReturnRefundRow] | None = None,
    status: int = 200,
    errors: dict[str, str] | None = None,
) -> HttpResponse:
    """The form with what the ledger says now; after a refused POST the typed values stay."""
    suggestion = return_selectors.refund_suggestion(page.row)
    if rows is None:
        rows = payment_selectors.return_refund_rows(page.row.order_id)
    posted = request.POST if request.method == "POST" else None
    context = present.refund_form(page, suggestion, rows, posted)
    context |= {
        "errors": errors or {},
        "form_key": uuid4(),  # one fresh one-time key per rendered form (MoneyFormKey)
        "issued": formage.issue(REFUND_SCOPE, page.row.number),
    }
    return protect(render(request, "portal/returns/refund.html", context, status=status))


def _outcome_message(
    request: HttpRequest, outcome: ReturnRefundOutcome, *, by_hand: bool, money: bool
) -> None:
    """What happened, from the outcome (its counts are PayPal parts only)."""
    hand = _("Cash / card / bank: pay the customer by hand.")
    if outcome.failed:
        messages.error(request, _("PayPal did not make the refund. Use Send again or Drop."))
    if outcome.not_sent:
        messages.error(request, _("The PayPal refund was not sent. Use Send again or Drop."))
    if outcome.pending:
        messages.info(request, _("The refund was sent to PayPal. It is not confirmed yet."))
    if outcome.completed:
        messages.success(request, _("The PayPal refund was completed."))
    if by_hand:
        messages.success(request, f"{_('Refund recorded.')} {hand}")
    elif not money:
        messages.success(
            request, _("Refund recorded. Nothing had been paid, so no money goes back.")
        )


@require_role(Role.OWNER)
@reauthentication_required()  # no `allow_get`: the password comes BEFORE the form (plan-008 R2)
@require_http_methods(["GET", "POST"])
@never_cache
def return_refund(request: HttpRequest, number: str) -> HttpResponse:
    return_id = return_id_of(number)
    page = return_selectors.return_page(number, owner=True)
    if page is None:
        raise Http404("No such return")
    if request.method != "POST":
        if page.row.status != ReturnStatus.RECEIVED:
            messages.error(request, _("This status change is not allowed."))
            return _detail(number)
        return _refund_page(request, page)

    # allauth replays an abandoned POST after a later password: refuse an old page
    if not formage.is_fresh(REFUND_SCOPE, request.POST.get("issued", ""), number, request):
        messages.error(request, str(formage.TOO_OLD))
        return _detail(number)
    form = forms.RefundForm(request.POST)
    allocations, bad_rows = forms.read_allocations(request.POST)
    if not form.is_valid() or bad_rows:
        errors = {name: " ".join(texts) for name, texts in form.errors.items()}
        if bad_rows:
            errors["alloc"] = _("Enter a valid amount, like 49.90.")
        if {"form_key", "expected_paid", "expected_goods_value"} & set(errors):
            errors["form"] = _("The form is incomplete. Reopen the page.")
        return _refund_page(request, page, status=422, errors=errors)
    data = form.cleaned_data
    rows = payment_selectors.return_refund_rows(page.row.order_id)
    methods = {r.payment.pk: r.method for r in rows}
    used = {pk for pk, amount in allocations.items() if amount > Decimal("0")}
    try:
        outcome = refund_return(
            return_id,
            actor=order_present.current_user(request),
            data=ReturnRefundInput(
                total=data["total"],
                shipping=data["shipping"],
                allocations=allocations,
                expected_paid=data["expected_paid"],
                expected_goods_value=data["expected_goods_value"],
                form_key=data["form_key"],
                adjust_reason=data["adjust_reason"],
                note=data["note"],
            ),
        )
    except ValidationFailed as exc:
        errors = {key: " ".join(translate(m) for m in items) for key, items in exc.errors.items()}
        return _refund_page(request, page, rows=rows, status=status_of(exc), errors=errors)
    except OrderError as exc:
        return _refused(request, number, exc)
    _outcome_message(
        request,
        outcome,
        by_hand=any(methods.get(pk) not in (None, "paypal") for pk in used),
        money=bool(used),
    )
    return _detail(number)


# --- a failed PayPal part -----------------------------------------------------------------------
def _state_of(part: ReturnRefund) -> str:
    return payment_selectors.return_part_states([part.pk]).get(part.pk, "")


def _retry_value(number: str, part_id: int) -> str:
    """What the Send-again token stands for: any new attempt makes older confirm pages stale."""
    return f"{number}:{part_id}:{payment_selectors.return_attempt_count(part_id)}"


def _retry_page(request: HttpRequest, number: str, part: ReturnRefund) -> HttpResponse:
    context = {
        "number": number,
        "amount": part.amount,
        "back_url": present.url("return_detail", number),
        "issued": formage.issue(RETRY_SCOPE, _retry_value(number, part.pk)),
    }
    return protect(render(request, "portal/returns/retry.html", context))


@require_role(Role.OWNER)
@reauthentication_required()
@require_http_methods(["GET", "POST"])
@never_cache
def return_part_retry(request: HttpRequest, number: str, part_id: int) -> HttpResponse:
    """A confirm page behind the password, then the send. allauth replays an abandoned POST
    after a later password, so the POST must come from a fresh page. The service sends only a
    part that may still be sent."""
    part = _part_of(number, part_id)
    if request.method != "POST":
        open_part = part.status in (ReturnPartStatus.PENDING, ReturnPartStatus.FAILED)
        if not open_part or _state_of(part):
            messages.error(request, _("This status change is not allowed."))
            return _detail(number)
        return _retry_page(request, number, part)

    token = request.POST.get("issued", "")
    if not formage.is_fresh(RETRY_SCOPE, token, _retry_value(number, part_id), request):
        messages.error(request, str(formage.TOO_OLD))
        return _detail(number)
    try:
        attempt = retry_return_part(part.pk, actor=order_present.current_user(request))
    except OrderError as exc:
        return _refused(request, number, exc)
    if attempt.status == RefundStatus.COMPLETED:
        messages.success(request, _("The PayPal refund was completed."))
    elif attempt.status == RefundStatus.FAILED:
        messages.error(request, _("PayPal did not make the refund. Use Send again or Drop."))
    else:
        messages.info(request, _("The refund was sent to PayPal. It is not confirmed yet."))
    return _detail(number)


def _drop_page(
    request: HttpRequest,
    number: str,
    part_id: int,
    *,
    expected: str,
    value: str = "",
    error: str = "",
    status: int = 200,
) -> HttpResponse:
    context: dict[str, Any] = {
        "plain": True,  # a gated money step: its own shell, not boosted
        "title": _("Drop refund part"),
        "number": number,
        "hint": _("This PayPal refund will not be sent again. No personal data here."),
        "button": _("Drop part"),
        "danger": True,
        "value": value,
        "error": error,
        "back_url": present.url("return_detail", number),
        "expected_status": expected,
        "issued": formage.issue(DROP_SCOPE, f"{number}:{part_id}"),
    }
    return protect(render(request, "portal/returns/reason.html", context, status=status))


@require_role(Role.OWNER)
@reauthentication_required()
@require_http_methods(["GET", "POST"])
@never_cache
def return_part_drop(request: HttpRequest, number: str, part_id: int) -> HttpResponse:
    part = _part_of(number, part_id)
    if request.method != "POST":
        stuck = part.status == ReturnPartStatus.PENDING and _state_of(part) == "stranded"
        if part.status != ReturnPartStatus.FAILED and not stuck:
            messages.error(request, _("This status change is not allowed."))
            return _detail(number)
        return _drop_page(request, number, part_id, expected=part.status)

    token = request.POST.get("issued", "")
    if not formage.is_fresh(DROP_SCOPE, token, f"{number}:{part_id}", request):
        messages.error(request, str(formage.TOO_OLD))
        return _detail(number)
    reason = request.POST.get("reason", "")
    try:
        drop_paypal_part(
            part.pk,
            actor=order_present.current_user(request),
            reason=reason,
            expected_status=request.POST.get("expected_status", ""),
        )
    except ValidationFailed as exc:
        return _drop_page(
            request,
            number,
            part_id,
            expected=request.POST.get("expected_status", ""),
            value=reason,
            error=" ".join(banner(exc)),
            status=status_of(exc),
        )
    except OrderError as exc:
        return _refused(request, number, exc)
    messages.success(request, _("The refund part was dropped."))
    return _detail(number)
