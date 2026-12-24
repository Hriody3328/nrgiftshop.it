"""`POST /portal/orders/<number>/act/`: every plain order action (plan-008 section 2.3, 7).

The action key is looked up in one fixed dict (an unknown key is a 400, never a call by name).
Each handler parses its fields, calls one service and returns the success message; the services
re-check everything under the order lock. Refusals become messages and the answer is always a 303
(PRG); a role error is a 403. The owner's paid-order cancel and refused-deposit outcome go to the
re-auth confirm page (`needs_owner_confirm`)."""

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib import messages
from django.forms import Form
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.fulfilment.services import shipping
from apps.orders import actions
from apps.orders.errors import Msg, OrderError, StaleOrder, TransitionRefused
from apps.orders.models import Order
from apps.orders.selectors import balance, cancel_request_is_open
from apps.orders.services import cancel_request, ledger, lifecycle
from apps.portal.views import PORTAL_ROLES

from . import forms, present, texts
from .views import detail_url, fail, order_id_of, safe_next, see_other

Handler = Callable[[HttpRequest, Order], str]


class BadForm(Exception):
    """The posted fields do not have the right shape: the messages are already queued."""


def _data(request: HttpRequest, form_class: type[Form]) -> dict[str, Any]:
    form = form_class(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for text in errors:
                messages.error(request, str(text))
        raise BadForm
    return form.cleaned_data


def _guards(request: HttpRequest) -> dict[str, Any]:
    """What the screen showed, for the services' locked checks (`expected_status`,
    `expected_paid`). The owner's `/act/` shortcut is only taken while the order looks unpaid, so
    it always means "still unpaid" and ignores a posted figure; only the owner confirm page posts
    the real one."""
    status = request.POST.get("expected_status", "").strip() or None
    owner = present.role_of(request) == Role.OWNER
    match = request.resolver_match
    on_confirm_page = match is not None and match.url_name == "order_owner_action"
    paid: Decimal | None = None
    if owner and not on_confirm_page:
        paid = Decimal("0")
    else:
        raw = request.POST.get("expected_paid", "").strip()
        if raw:
            try:
                paid = Decimal(raw)
            except InvalidOperation:
                messages.error(request, _("Check the form."))
                raise BadForm from None
    return {"expected_status": status, "expected_paid": paid}


def _confirm(request: HttpRequest, order: Order) -> str:
    user = present.current_user(request)
    if order.payment_option == "B":
        lifecycle.confirm_b(order.pk, actor=user)
    elif order.payment_option == "C":
        lifecycle.confirm_c(order.pk, actor=user)
    else:
        raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
    return _("Order confirmed.")


def _reject(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.ReasonForm)
    lifecycle.reject(order.pk, actor=present.current_user(request), reason=data["reason"])
    return _("Order rejected.")


def _ship(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.ShipForm)
    shipping.ship_order(
        order.pk,
        actor=present.current_user(request),
        carrier=data["carrier"],
        tracking_number=data["tracking_number"],
    )
    if order.delivery_method == "express":
        return _("The order is out for delivery.")
    return _("Order shipped. The customer got the tracking link.")


def _ready(request: HttpRequest, order: Order) -> str:
    lifecycle.ready(order.pk, actor=present.current_user(request))
    return _("The order is ready for pickup. The customer got the PIN by email.")


def _deliver(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.PinForm)
    lifecycle.deliver(order.pk, actor=present.current_user(request), pin=data["pin"])
    return _("Order delivered.")


def _collect(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.CollectForm)
    lifecycle.collect_and_deliver(
        order.pk,
        actor=present.current_user(request),
        method=data["method"],
        amount=data["amount"],
        reference=data["reference"],
        pin=data["pin"],
    )
    return _("Payment collected and order delivered.")


def _pay(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.PayForm)
    ledger.record_staff_payment(
        order.pk,
        method=data["method"],
        amount=data["amount"],
        reference=data["reference"],
        actor=present.current_user(request),
        expected_balance=data["expected_balance"],
    )
    return _("Payment recorded.")


def _refuse(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.RefuseForm)
    owner = present.current_user(request).role == Role.OWNER
    lifecycle.refuse_delivery(
        order.pk,
        actor=present.current_user(request),
        reason=data["reason"],
        deposit=(data["deposit"] or None) if owner else None,
        **_guards(request),
    )
    return _("Delivery refusal recorded.")


def _cancel_message(order_id: int) -> str:
    status = Order.objects.filter(pk=order_id).values_list("status", flat=True).first()
    if status == "cancelling":
        return _("The order is cancelling. The owner refunds the money to finish it.")
    return _("Order cancelled.")


def _cancel(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.ReasonForm)
    lifecycle.start_cancel(
        order.pk, actor=present.current_user(request), reason=data["reason"], **_guards(request)
    )
    return _cancel_message(order.pk)


def _approve_cancel(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.NoteForm)
    lifecycle.start_cancel(
        order.pk,
        actor=present.current_user(request),
        reason=texts.APPROVE_REASON,
        from_request=True,
        note=data["note"],
        **_guards(request),
    )
    return _cancel_message(order.pk)


def _decline_cancel(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.ReasonForm)
    cancel_request.decline_cancellation(
        order.pk, actor=present.current_user(request), reason=data["reason"]
    )
    return _("Cancel request declined. The customer was told.")


def _retrack(request: HttpRequest, order: Order) -> str:
    data = _data(request, forms.RetrackForm)
    _shipment, changed = shipping.replace_tracking(
        order.pk,
        actor=present.current_user(request),
        carrier=data["carrier"],
        tracking_number=data["tracking_number"],
        reason=data["reason"],
        expected_shipment_id=data["expected_shipment_id"],
    )
    if not changed:
        return _("Nothing changed: this tracking number is already set.")
    return _("Tracking number changed. The customer got a new email.")


HANDLERS: dict[str, Handler] = {
    actions.CONFIRM: _confirm,
    actions.REJECT: _reject,
    actions.SHIP: _ship,
    actions.READY: _ready,
    actions.DELIVER: _deliver,
    actions.COLLECT: _collect,
    actions.PAY: _pay,
    actions.REFUSE: _refuse,
    actions.CANCEL: _cancel,
    actions.APPROVE_CANCEL: _approve_cancel,
    actions.DECLINE_CANCEL: _decline_cancel,
    actions.RETRACK: _retrack,
}


def owner_action_url(number: str, action: str) -> str:
    return reverse(
        "portal:order_owner_action",
        kwargs={"number": number, "action": action.replace("_", "-")},
    )


MONEY_ACTIONS = (actions.CANCEL, actions.APPROVE_CANCEL, actions.REFUSE)


def _owner_confirm_redirect(request: HttpRequest, order: Order, action: str) -> HttpResponse | None:
    """The owner acting on money goes through the password page first (S05)."""
    if present.role_of(request) != Role.OWNER:
        return None
    state = actions.action_state(
        order,
        role=Role.OWNER,
        bal=balance(order),
        in_flight=False,
        request_open=cancel_request_is_open(order),
        manual_confirm=True,  # only the money rows are asked here, and they ignore the switch
    )
    if not actions.needs_owner_confirm(action, state):
        return None
    return see_other(owner_action_url(order.number, action))


def _has_expected_balance(request: HttpRequest) -> bool:
    """The record-payment form always carries the balance it showed (S04); no value, no write."""
    try:
        Decimal(request.POST.get("expected_balance", "").strip())
    except InvalidOperation:
        return False
    return True


@require_role(*PORTAL_ROLES)
@require_POST
def order_act(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)
    action = request.POST.get("action", "")
    handler = HANDLERS.get(action)
    if handler is None:
        return HttpResponseBadRequest("Unknown action.")
    if action == actions.PAY and not _has_expected_balance(request):
        return HttpResponseBadRequest("expected_balance is required.")
    order = Order.objects.get(pk=order_id)
    target = safe_next(request, detail_url(number, action))
    redirect_to = _owner_confirm_redirect(request, order, action)
    if redirect_to is not None:
        return redirect_to
    try:
        text = handler(request, order)
    except BadForm:
        return see_other(target)
    except OrderError as exc:
        if (
            isinstance(exc, StaleOrder)
            and action in MONEY_ACTIONS
            and present.role_of(request) == Role.OWNER
        ):
            # the order looked unpaid but money arrived: password and the real choice
            return see_other(owner_action_url(number, action))
        fail(request, exc)
        return see_other(target)
    messages.success(request, text)
    return see_other(target)
