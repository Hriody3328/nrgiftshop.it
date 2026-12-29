"""PayPal QR at the counter (plan-024 §7): the page of one held sale, its QR, the live status, the
payment check, and switching to another payment or cancelling.

Thin: `orders.services.counter_paypal` owns every rule and `payments` talks to PayPal. "Paid"
comes only from the database. The raw pay token lives only in the QR answer of `paypal_qr`
(`no-store`): never in a portal URL, a message, the session or a log, and a page load never
replaces a QR that was already shown.

On the counter page the same views answer inside its dialog (`?modal=1`, owner 2026-12-29): the
cashier never leaves the counter sale. A paid or switched sale moves the counter page to its
"Sale done" dialog (`done_url`). A direct visit, or a browser without JavaScript, still gets the
full page.
"""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from functools import wraps
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role, User
from apps.accounts.permissions import require_role
from apps.core import ratelimit
from apps.core.middleware import keep_session_expiry
from apps.orders import hooks
from apps.orders.errors import (
    OrderError,
    PaymentInFlight,
    PermissionDeniedError,
    ValidationFailed,
)
from apps.orders.models import Channel, Order, OrderEvent, OrderStatus
from apps.orders.selectors import balance
from apps.orders.services.counter_paypal import (
    HoldRefused,
    cancel_held,
    renew_hold,
    switch_payment,
)
from apps.orders.services.pay_token import pay_token_live
from apps.payments import selectors as payment_selectors
from apps.payments.services import reconcile
from apps.portal.dialogs import go_to, in_modal
from apps.portal.orders.present import paypal_url
from apps.portal.orders.views import see_other
from apps.portal.payments.views import pay_url, qr_svg
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES
from apps.stock.errors import StockError

from .forms import MethodChoices, private_page
from .views_counter import done_url, staff_methods

POLL_SECONDS = 3
SLOW_POLL_SECONDS = 15  # waiting for the owner (review, refund): staff see when it is settled
CLOSING = timedelta(minutes=2)  # less than this left: PayPal can no longer be started
CHECK_LIMIT = 6  # "Check payment" taps per order and window
CHECK_WINDOW = 60
# states that may still change by themselves: the status fragment polls in these only
LIVE_STATES = ("waiting", "closing", "process", "over")
SLOW_STATES = ("review", "refund")  # delivered, expired and cancelled without money are final

DO_NOT_TAKE = gettext_lazy(
    "PayPal is checking the payment. Do not give the goods. Do not take other money yet."
)
CHECK_TEXTS = {
    reconcile.CheckResult.IN_PROCESS: DO_NOT_TAKE,
    reconcile.CheckResult.DECLINED: gettext_lazy(
        "The payment was declined. The customer can try again."
    ),
    reconcile.CheckResult.WAITING: gettext_lazy("Not paid yet."),
    reconcile.CheckResult.UNAVAILABLE: gettext_lazy(
        "PayPal is not reachable. Try again, or take cash, card or bank transfer."
    ),
}


def _sale(number: str) -> Order:
    """A PayPal counter sale: an unknown number, an online order or a cash sale is a 404.

    `qr_version` (0: no QR yet) is the id of the newest `pay_token_issued` event: it tells the
    page that another tab or till made a new QR, and says nothing about the token."""
    issued = OrderEvent.objects.filter(order_id=OuterRef("pk"), type="pay_token_issued")
    order = (
        Order.objects.filter(number=number, channel=Channel.STORE, payment_option="A")
        .annotate(qr_version=Coalesce(Subquery(issued.order_by("-pk").values("pk")[:1]), 0))
        .first()
    )
    if order is None:
        raise Http404("No such sale")
    return order


def _user(request: HttpRequest) -> User:
    return request.user  # type: ignore[return-value]


def _is_htmx(request: HttpRequest) -> bool:
    return bool(request.headers.get("HX-Request"))


def sale_state(order: Order) -> str:
    """Where the sale stands, from the database only: `paid`, `process`, `refund`, `review`,
    `expired`, `cancelled`, `over` (time is up, the tick has not run), `closing` or `waiting`."""
    if order.delivered_at is not None:
        return "paid"
    paid = balance(order).paid
    ended = order.status in (OrderStatus.CANCELLING, OrderStatus.CANCELLED, OrderStatus.EXPIRED)
    if ended and paid > 0:  # before the in-flight test: that one is the refund
        return "refund"
    if hooks.fire_has_payment_in_flight(order):
        return "process"
    if order.needs_review or (not ended and paid != 0):
        return "review"
    if ended:
        return "expired" if order.status == OrderStatus.EXPIRED else "cancelled"
    left = order.expires_at - timezone.now() if order.expires_at else timedelta(0)
    if left <= timedelta(0):
        return "over"
    return "closing" if left < CLOSING else "waiting"


def _box_of(order: Order, state: str) -> str:
    """What the QR column holds. "image" is only ever set by `paypal_qr` itself."""
    if state == "waiting":
        if not order.pay_token_hash:
            return "load"
        # spent by a payment PayPal refused in the end: the QR shown before is dead
        return "shown" if pay_token_live(order) else "dead"
    if state == "process":  # hidden while PayPal works (CSS); ready for when it lets go
        return "shown"
    return "closing" if state == "closing" else "none"


def _qr_key(order: Order) -> str:
    """The poll's `v`: the QR version, marked once its token is no longer live."""
    version: int = order.qr_version  # type: ignore[attr-defined]
    return f"{version}x" if version and not pay_token_live(order) else str(version)


def _poll_key(order: Order, state: str) -> str:
    """The poll's `s`: the state, plus what changes the text inside it (no query while waiting)."""
    if state == "review" and balance(order).paid != 0:
        return "review-money"
    if state == "refund" and hooks.fire_has_payment_in_flight(order):
        return "refund-pending"
    return state


def _context(request: HttpRequest, order: Order, state: str) -> dict[str, Any]:
    kwargs = {"number": order.number}
    modal = in_modal(request)
    q = "?modal=1" if modal else ""  # the dialog's forms answer into the dialog again
    owner = getattr(request.user, "role", "") == Role.OWNER
    paid_money = state in SLOW_STATES and balance(order).paid != 0
    poll_key = _poll_key(order, state)
    return {
        "order": order,
        "state": state,
        "polling": state in LIVE_STATES or state in SLOW_STATES,
        "poll_seconds": SLOW_POLL_SECONDS if state in SLOW_STATES else POLL_SECONDS,
        "poll_key": poll_key,
        "qr_version": _qr_key(order),
        "is_owner": owner,
        "paid_money": paid_money,
        "refund_pending": poll_key == "refund-pending",
        # money on the sale: cancelled from the order page only (the owner's password step);
        # a flagged sale: the owner only
        "can_cancel": order.status == OrderStatus.NEW
        and not paid_money
        and (owner or not order.needs_review),
        "methods": staff_methods(),
        "modal": modal,
        "status_url": reverse("portal:counter_paypal_status", kwargs=kwargs),
        "qr_url": reverse("portal:counter_paypal_qr", kwargs=kwargs) + q,
        "check_url": reverse("portal:counter_paypal_check", kwargs=kwargs) + q,
        "switch_url": reverse("portal:counter_paypal_switch", kwargs=kwargs) + q,
        "cancel_url": reverse("portal:counter_paypal_cancel", kwargs=kwargs) + q,
    }


def _page(request: HttpRequest, order: Order, *, status: int = 200, **extra: Any) -> HttpResponse:
    state = sale_state(order)
    context = {**_context(request, order, state), "qr_state": _box_of(order, state), **extra}
    if context["modal"]:
        # htmx leaves a 400 unswapped: a refused form in the dialog answers 422 and stays in it
        template, status = "portal/counter/_paypal_modal.html", 422 if status == 400 else status
    else:
        template = "portal/counter/paypal.html"
    return render(request, template, context, status=status)


def _fragment(request: HttpRequest, order: Order, state: str, **extra: Any) -> str:
    context = {**_context(request, order, state), **extra}
    return render_to_string("portal/counter/_paypal_fragment.html", context, request=request)


def _changed(order: Order, state: str) -> dict[str, Any]:
    """The out-of-band parts after the state changed: status, actions and, unless the QR must
    stay (waiting with a live token) or is only hidden (process), the QR column."""
    box = _box_of(order, state)
    return {
        "oob_status": True,
        "oob_actions": True,
        "oob_qr": box == "dead" or state not in ("waiting", "process"),
        "qr_state": box,
    }


def _to_done(request: HttpRequest, order: Order) -> HttpResponse:
    response = HttpResponse()
    response["HX-Location"] = done_url(order.number, modal=in_modal(request))
    return response


# --- the page ----------------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_GET
@private_page
def paypal_page(request: HttpRequest, number: str) -> HttpResponse:
    order = _sale(number)
    if order.delivered_at is not None:
        if in_modal(request):
            return go_to(done_url(order.number, modal=True))
        return see_other(reverse("portal:counter_done", kwargs={"number": order.number}))
    return _page(request, order)


# --- the QR ------------------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_POST
@private_page
def paypal_qr(request: HttpRequest, number: str) -> HttpResponse:
    """A new QR (`first=1`: only if none was ever made). The answer is the one place the pay
    link exists."""
    order = _sale(number)
    first = request.POST.get("first") == "1"
    if not payment_selectors.paypal_ready():
        return _qr_refused(
            request, order, first, _("PayPal is not available. Choose cash, card or bank transfer.")
        )
    try:
        token = renew_hold(order.pk, actor=_user(request), first_only=first)
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except PaymentInFlight:
        return _qr_refused(request, order, first, str(DO_NOT_TAKE))
    except HoldRefused as exc:
        text = "" if exc.code == "already_shown" else translate(exc.reasons[0])
        return _qr_refused(request, order, first, text)
    except OrderError as exc:
        return _qr_refused(request, order, first, translate(exc.reasons[0]))
    order = _sale(number)
    link = pay_url(request, order, token)
    qr = {"qr": qr_svg(link), "link": link}
    if not _is_htmx(request):  # without JavaScript: the whole page with the QR in it
        return _page(request, order, qr_state="image", **qr)
    state = sale_state(order)
    return HttpResponse(
        _fragment(
            request,
            order,
            state,
            qr_part=True,
            qr_state="image",
            oob_status=True,
            oob_msg=True,
            **qr,
        )
    )


def _qr_refused(request: HttpRequest, order: Order, first: bool, text: str) -> HttpResponse:
    """409 with the reason (`""`: the QR was already shown). A QR that may be on screen stays:
    after "New QR" the reason goes to the message line, not over the image."""
    order = _sale(order.number)
    if not _is_htmx(request):
        if text:
            messages.error(request, text)
        return _page(request, order, status=409)
    state = sale_state(order)
    parts = _changed(order, state)
    box = parts.pop("qr_state")
    if text and not first:
        response = HttpResponse(
            _fragment(request, order, state, message=text, qr_state=box, **parts), status=409
        )
        response["HX-Retarget"] = "#cp-msg"
        response["HX-Reswap"] = "innerHTML"
        return response
    parts.pop("oob_qr")
    if text:
        box = "error"
    body = _fragment(request, order, state, qr_part=True, qr_state=box, qr_error=text, **parts)
    return HttpResponse(body, status=409)


# --- live status -------------------------------------------------------------------------------
def _sign_in_for_polls(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """A poll of someone no longer signed in as staff must not swap the login page into the
    status box: the browser is sent to the sale's page instead (which asks to sign in), and 286
    stops the poll."""

    @wraps(view)
    def wrapper(request: HttpRequest, number: str) -> HttpResponse:
        user: Any = request.user
        allowed = user.is_active and getattr(user, "role", None) in PORTAL_ROLES
        if not allowed and _is_htmx(request):
            response = HttpResponse(status=286)
            response["HX-Redirect"] = paypal_url(number)
            return response
        return view(request, number)

    return wrapper


@keep_session_expiry
@_sign_in_for_polls
@require_role(*PORTAL_ROLES)
@require_GET
@private_page
def paypal_status(request: HttpRequest, number: str) -> HttpResponse:
    """The poll (3 s; 15 s in review / refund): database reads only, never PayPal. `s` is what the
    page shows and `v` its QR version; nothing new answers 204, so the page (and what the person
    is typing) is left alone. A newer or spent QR replaces the dead image."""
    order = _sale(number)
    state = sale_state(order)
    if state == "paid":
        return _to_done(request, order)
    seen = request.GET.get("v")
    new_qr = seen is not None and seen != _qr_key(order)
    shown = request.GET.get("s", "")
    if shown == _poll_key(order, state) and not new_qr:
        return HttpResponse(status=204)
    # a new QR alone leaves the actions (and a half-typed reference) as they are
    same_state = shown == state
    parts = {"qr_state": _box_of(order, state)} if same_state else _changed(order, state)
    parts.pop("oob_status", None)
    if new_qr:
        parts["oob_qr"] = True
    return HttpResponse(_fragment(request, order, state, status_part=True, oob_msg=True, **parts))


# --- check payment -----------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_POST
@private_page
def paypal_check(request: HttpRequest, number: str) -> HttpResponse:
    """Ask PayPal about the open attempt now. No transaction and no Order lock here."""
    order = _sale(number)
    result = None
    if order.delivered_at is None:
        verdict = ratelimit.hit(
            "portal:paypal-check", str(order.pk), limit=CHECK_LIMIT, window_seconds=CHECK_WINDOW
        )
        if not verdict:
            text = _("Too many checks. Wait a moment.")
            if _is_htmx(request):
                response = HttpResponse(_fragment(request, order, "", message=text), status=429)
            else:
                messages.error(request, text)
                response = _page(request, order, status=429)
            response["Retry-After"] = str(verdict.retry_after)
            return response
        result = reconcile.check_order(order.pk)
        order = _sale(number)
    state = sale_state(order)
    text = str(CHECK_TEXTS[result]) if result in CHECK_TEXTS else ""
    if not _is_htmx(request):
        if state == "paid":
            return see_other(reverse("portal:counter_done", kwargs={"number": order.number}))
        if text:
            messages.info(request, text)
        return _page(request, order)
    if state == "paid":
        return _to_done(request, order)
    parts = {} if request.POST.get("s") == state else _changed(order, state)
    return HttpResponse(_fragment(request, order, state, message=text, **parts))


# --- switch and cancel -------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_POST
@private_page
def paypal_switch(request: HttpRequest, number: str) -> HttpResponse:
    """The customer pays cash / card / bank instead."""
    order = _sale(number)
    form = MethodChoices(request.POST)
    if not form.is_valid():
        for texts in form.errors.values():
            for text in texts:
                messages.error(request, str(text))
        return _page(request, order, status=400)
    try:
        switch_payment(
            order.pk,
            method=form.cleaned_data["method"],
            reference=form.cleaned_data["reference"],
            actor=_user(request),
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        for errors in exc.errors.values():
            for error in errors:
                messages.error(request, translate(error))
        return _refused(request, order, 400)
    except PaymentInFlight:
        messages.error(request, str(DO_NOT_TAKE))
        return _refused(request, order, 409)
    except (OrderError, StockError) as exc:
        reasons = getattr(exc, "reasons", None)
        messages.error(request, translate(reasons[0]) if reasons else _("Not allowed now."))
        return _refused(request, order, 409)
    if in_modal(request):
        return go_to(done_url(order.number, modal=True))
    return see_other(reverse("portal:counter_done", kwargs={"number": order.number}))


@require_role(*PORTAL_ROLES)
@require_POST
@private_page
def paypal_cancel(request: HttpRequest, number: str) -> HttpResponse:
    order = _sale(number)
    if order.status == OrderStatus.NEW and balance(order).paid != 0:
        # the owner cancels a paid sale from the order page, behind the password step
        messages.error(
            request, _("This sale already has money on it. The owner cancels it on the order page.")
        )
        return _refused(request, order, 409)
    try:
        cancel_held(order, actor=_user(request), expected_paid=Decimal("0"))
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except PaymentInFlight:
        messages.error(request, str(DO_NOT_TAKE))
        return _refused(request, order, 409)
    except OrderError as exc:
        messages.error(request, translate(exc.reasons[0]) if exc.reasons else _("Not allowed now."))
        return _refused(request, order, 409)
    if in_modal(request):  # the dialog shows the cancelled sale (and "Start again")
        return _page(request, _sale(order.number))
    return see_other(paypal_url(order.number))


def _refused(request: HttpRequest, order: Order, status: int) -> HttpResponse:
    return _page(request, _sale(order.number), status=status)
