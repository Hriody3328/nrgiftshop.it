"""Owner-only order actions behind a fresh password (plan-008 F15, S05, R2).

`/portal/orders/<number>/owner/<action>/`: GET shows a confirm page, POST acts. The view is
`require_role(owner)` outermost (staff get a 403 and never see a password prompt) and then allauth
`reauthentication_required()` (through `password_first`) WITHOUT `allow_get`: the password comes
before the form. allauth keeps a POST that hit the password wall and replays it through this view
after the password, so every POST must be safe to run twice and must not act on an old
page. The choice, in order:

1. a one-time `form_key` is issued with each GET and kept in the session together with its issue
   time; the POST consumes it, so a replay of a POST that already acted (or a second tap) finds no
   key and is refused, and a key older than 15 minutes is refused too (an abandoned POST replayed
   hours later: M1). The session key is a convenience, NOT a lock: two parallel requests can both
   pass it;
2. the form carries what the page showed (`expected_status`, `expected_paid`, and the PIN version
   for Reset PIN); the services compare them under the order row lock, in the same transaction as
   the write, and raise `StaleOrder` on a mismatch (this is the real guard);
3. the services also re-check status, role and the money rules under that lock.

The order page opens these forms in its dialog (`?modal=1`): the password comes in the
dialog too, a POST that hits the wall there is dropped (never replayed), and the rules above are
the same. The full pages stay without HTMX. A missing reason is a 422 (the page again,
with the error)."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.orders import actions
from apps.orders.errors import OrderError, StaleOrder, ValidationFailed
from apps.orders.models import Order
from apps.orders.selectors import Balance, balance, cancel_request_is_open
from apps.orders.services import lifecycle, verified
from apps.portal.dialogs import in_modal
from apps.portal.password_step import password_first
from apps.shop import selectors as shop_selectors

from . import formage, forms, present, texts
from .views import detail_url, fail, protect, to_order
from .views_actions import HANDLERS, BadForm

KEYS = "order_owner_keys"  # session: one-time form key -> "<number>:<action>"
KEEP_KEYS = 20
Runner = Callable[[HttpRequest, Order, dict[str, Any]], str]


@dataclass(frozen=True)
class Spec:
    key: str
    title: Any
    question: Any
    button: Any
    reason: bool = True  # the reason is required
    note: bool = False  # an optional note (approve)
    deposit: bool = False  # the deposit outcome (refuse)
    pin: bool = False  # the form carries the PIN version


SPECS: dict[str, Spec] = {
    "switch-to-c": Spec(
        actions.SWITCH_TO_C,
        gettext_lazy("Switch to pay-later"),
        gettext_lazy(
            "The customer will pay on delivery or pickup instead of online. "
            "Open payment attempts are cancelled."
        ),
        gettext_lazy("Switch to pay-later"),
    ),
    "reset-pin": Spec(
        actions.RESET_PIN,
        gettext_lazy("Reset pickup PIN"),
        gettext_lazy("The old PIN stops working and the wrong-PIN count starts again."),
        gettext_lazy("Reset PIN"),
        pin=True,
    ),
    "abort-cancel": Spec(
        actions.ABORT_CANCEL,
        gettext_lazy("Abort the cancel"),
        gettext_lazy("The order goes back to where it was before the cancel started."),
        gettext_lazy("Abort cancel"),
    ),
    "remove-verified": Spec(
        actions.REMOVE_VERIFIED,
        gettext_lazy("Remove Verified"),
        gettext_lazy(
            "The customer loses the Verified badge and cannot pay later until it is given again."
        ),
        gettext_lazy("Remove Verified"),
    ),
    "cancel": Spec(
        actions.CANCEL,
        gettext_lazy("Cancel this order"),
        gettext_lazy(
            "Money was paid on this order. It goes to Cancelling until the money is "
            "refunded in the money panel."
        ),
        gettext_lazy("Cancel order"),
    ),
    "approve-cancel": Spec(
        actions.APPROVE_CANCEL,
        gettext_lazy("Approve the cancel request"),
        gettext_lazy(
            "Money was paid on this order. It goes to Cancelling until the money is "
            "refunded in the money panel."
        ),
        gettext_lazy("Approve and cancel"),
        reason=False,
        note=True,
    ),
    "refuse": Spec(
        actions.REFUSE,
        gettext_lazy("Delivery refused"),
        gettext_lazy("Choose what happens to the money the customer already paid."),
        gettext_lazy("Record refusal"),
        deposit=True,
    ),
}

ICONS = {  # of the dialog's head
    actions.SWITCH_TO_C: "swap",
    actions.RESET_PIN: "lock",
    actions.ABORT_CANCEL: "undo",
    actions.CANCEL: "close",
    actions.APPROVE_CANCEL: "check",
    actions.REFUSE: "truck",
}


# --- one-time keys ------------------------------------------------------------------------------
def _issue_key(request: HttpRequest, tag: str) -> str:
    key = uuid4().hex
    keys = dict(list(request.session.get(KEYS, {}).items())[-(KEEP_KEYS - 1) :])
    keys[key] = {"tag": tag, "at": time.time()}
    request.session[KEYS] = keys
    return key


def _use_key(request: HttpRequest, key: str, tag: str) -> str:
    """Consumes the key: "ok", "old" (issued more than `formage.MAX_AGE` ago) or "missing"."""
    keys = dict(request.session.get(KEYS, {}))
    entry = keys.pop(key, None) if key else None
    if not isinstance(entry, dict) or entry.get("tag") != tag:
        return "missing"
    request.session[KEYS] = keys
    at = entry.get("at")
    if not isinstance(at, int | float) or not 0 <= time.time() - at <= formage.MAX_AGE:
        return "old"
    if not formage.issued_after_login(request, at):  # a replay after a newer password
        return "old"
    return "ok"


# --- the checks and the actions -----------------------------------------------------------------
def _state(request: HttpRequest, order: Order, bal: Balance) -> actions.ActionState:
    """The owner's action state from the order row and its balance only (a confirm page may not
    spend 12 queries). What it cannot know is assumed allowed; the service answers for real."""
    return actions.action_state(
        order,
        role=Role.OWNER,
        bal=bal,
        in_flight=False,
        request_open=cancel_request_is_open(order),
        viewer=present.current_user(request),
        customer_verified=order.user_id is not None,
        pay_later_delivery_ok=True,
        manual_confirm=shop_selectors.get_settings().manual_confirm_enabled,
    )


def _check_shown(spec: Spec, data: dict[str, Any]) -> None:
    """A POST without the values the page showed cannot be checked: refuse it (the services
    compare the values that are there, under the lock)."""
    if not data["expected_status"]:
        raise StaleOrder
    needs_paid = spec.key in (*SHARED, actions.SWITCH_TO_C, actions.ABORT_CANCEL)
    if needs_paid and data["expected_paid"] is None:
        raise StaleOrder
    if spec.pin and data["expected_pin_version"] is None:
        raise StaleOrder


def _reset_pin(request: HttpRequest, order: Order, data: dict[str, Any]) -> str:
    lifecycle.reset_pin(
        order.pk,
        actor=present.current_user(request),
        reason=data["reason"],
        expected_pin_version=data["expected_pin_version"],
    )
    return _("Pickup PIN reset.")


def _switch(request: HttpRequest, order: Order, data: dict[str, Any]) -> str:
    lifecycle.switch_to_c(
        order.pk,
        actor=present.current_user(request),
        reason=data["reason"],
        expected_status=data["expected_status"],
        expected_paid=data["expected_paid"],
    )
    return _("The order is now pay-later.")


def _abort(request: HttpRequest, order: Order, data: dict[str, Any]) -> str:
    lifecycle.abort_cancel(
        order.pk,
        actor=present.current_user(request),
        reason=data["reason"],
        expected_status=data["expected_status"],
        expected_paid=data["expected_paid"],
    )
    return _("The cancel was aborted.")


def _remove_verified(request: HttpRequest, order: Order, data: dict[str, Any]) -> str:
    if order.user_id is None:
        raise Http404("No customer account")
    try:
        done = verified.owner_revoke_verified(
            order.user_id, actor=present.current_user(request), reason=data["reason"]
        )
    except ValidationFailed as exc:
        if "customer" in exc.errors:
            raise Http404("No such customer") from None
        raise
    return _("Verified was removed.") if done else _("The customer was not Verified.")


RUNNERS: dict[str, Runner] = {
    actions.SWITCH_TO_C: _switch,
    actions.RESET_PIN: _reset_pin,
    actions.ABORT_CANCEL: _abort,
    actions.REMOVE_VERIFIED: _remove_verified,
}
# cancel, approve and refuse are the same calls as on `/act/` (same POST field names)
SHARED = (actions.CANCEL, actions.APPROVE_CANCEL, actions.REFUSE)


def _run(request: HttpRequest, order: Order, spec: Spec, data: dict[str, Any]) -> str:
    if spec.key in SHARED:
        return HANDLERS[spec.key](request, order)
    return RUNNERS[spec.key](request, order, data)


# --- the page -----------------------------------------------------------------------------------
def _page(
    request: HttpRequest,
    order: Order,
    bal: Balance,
    slug: str,
    spec: Spec,
    *,
    status: int = 200,
    errors: dict[str, str] | None = None,
    posted: dict[str, Any] | None = None,
) -> HttpResponse:
    context = {
        "spec": spec,
        "icon": ICONS.get(spec.key, "shield"),
        "slug": slug,
        "order": order,
        "status_label": texts.status_label(order.status),
        "bal": bal,
        "form_key": _issue_key(request, f"{order.number}:{slug}"),
        "errors": errors or {},
        "posted": posted or {},
        "deposit_default": shop_selectors.get_settings().refused_deposit_default,
        "deposits": (("keep", _("Keep the money")), ("refund", _("Refund it later"))),
        "action_url": reverse(
            "portal:order_owner_action", kwargs={"number": order.number, "action": slug}
        ),
        "back_url": detail_url(order.number),
    }
    name = "_owner_action_modal" if in_modal(request) else "owner_action"
    return protect(render(request, f"portal/orders/{name}.html", context, status=status))


@require_role(Role.OWNER)
@password_first
@require_http_methods(["GET", "POST"])
def order_owner_action(request: HttpRequest, number: str, action: str) -> HttpResponse:
    spec = SPECS[action]
    order = Order.objects.filter(number=number).first()
    if order is None:
        raise Http404("No such order")
    bal = balance(order)
    if spec.key not in actions.available_actions(_state(request, order, bal)):
        messages.error(request, _("This is not possible now."))
        return to_order(request, number)
    if request.method == "GET":
        return _page(request, order, bal, action, spec)

    form = forms.OwnerForm(request.POST)
    if not form.is_valid():
        return _page(
            request, order, bal, action, spec, status=422, errors={"form": _("Check the form.")}
        )
    data = form.cleaned_data
    if spec.reason and not data["reason"]:
        return _page(
            request,
            order,
            bal,
            action,
            spec,
            status=422,
            errors={"reason": _("Give a reason.")},
            posted=data,
        )
    used = _use_key(request, data["form_key"], f"{number}:{action}")
    if used == "old":
        messages.error(request, str(formage.TOO_OLD))
        return to_order(request, number)
    if used != "ok":
        messages.error(request, _("The order changed since you opened it."))
        return to_order(request, number)
    try:
        _check_shown(spec, data)
        text = _run(request, order, spec, data)
    except StaleOrder:
        messages.error(request, _("The order changed since you opened it."))
        return to_order(request, number)
    except BadForm:
        return _page(request, order, bal, action, spec, status=422, posted=data)
    except ValidationFailed as exc:
        fail(request, exc)
        return _page(request, order, bal, action, spec, status=422, posted=data)
    except OrderError as exc:
        fail(request, exc)
        return to_order(request, number)
    messages.success(request, text)
    return to_order(request, number)
