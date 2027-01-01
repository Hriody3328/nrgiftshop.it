"""Money screens (plan-006 WP7): the review list, one order's money panel (owner), and the QR
collect screen (staff or owner). Thin: forms check shape, `apps.payments` / `apps.orders`
services own the rules and the PayPal calls; the portal never touches PayPal itself."""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role, User
from apps.accounts.permissions import require_role
from apps.core.hosts import shop_url, split_enabled
from apps.orders.errors import OrderError, PermissionDeniedError, StaleOrder, ValidationFailed
from apps.orders.models import Channel, Order
from apps.orders.selectors import balance, latest_flag_event_id
from apps.orders.services import ledger, review
from apps.orders.services.pay_token import issue_pay_token
from apps.payments.models import RefundStatus
from apps.payments.services import gate, refunds
from apps.portal.dialogs import in_modal
from apps.portal.orders import formage
from apps.portal.orders import present as order_present
from apps.portal.orders import texts as order_texts
from apps.portal.orders.views import protect, see_other
from apps.portal.password_step import password_first
from apps.portal.stock.texts import translate

from . import present, selectors
from .forms import (
    ClassifyForm,
    ClearReviewForm,
    CreditForm,
    ManualRefundForm,
    RefundForm,
    ReleaseUnknownForm,
    ReverseForm,
)

STAFF_ROLES = (Role.OWNER, Role.STAFF)
FORM_SCOPE = "money"  # the signed `issued` field of every money-panel form (M1)
POLL_SECONDS = 3

REASON_LABELS = {
    "cancel": gettext_lazy("Order cancelled"),
    "refused": gettext_lazy("Delivery refused"),
    "late": gettext_lazy("Payment arrived late"),
    "correction": gettext_lazy("Correction (overpaid)"),
    "return": gettext_lazy("Return"),
    "dashboard": gettext_lazy("PayPal dashboard"),
}


MANUAL_CODE_LABELS = {
    "cancel": gettext_lazy("Order cancelled"),
    "refused": gettext_lazy("Delivery refused"),
    "late": gettext_lazy("Late refund (order closed)"),
    "correction": gettext_lazy("Correction (overpaid)"),
    # display only: the form offers `panel.refund_codes`, which never holds `return`
    "return": gettext_lazy("Return"),
}


# Ready texts for the "why" boxes: a tap fills the box (payments.js), the owner can still type.
QUICK_REASONS = {
    "clear": (
        gettext_lazy("Checked, all in order"),
        gettext_lazy("Checked in PayPal"),
        gettext_lazy("Settled with the customer"),
    ),
    "credit": (
        gettext_lazy("Price agreed"),
        gettext_lazy("Small damage"),
        gettext_lazy("Goodwill"),
    ),
    "refund": (gettext_lazy("Money given back"), gettext_lazy("Agreed with the customer")),
    "reverse": (
        gettext_lazy("Typed by mistake"),
        gettext_lazy("Wrong amount"),
        gettext_lazy("Wrong method"),
    ),
}


def _get_order(number: str) -> Order:
    order = selectors.order_by_number(number)
    if order is None:
        raise Http404
    return order


def _user(request: HttpRequest) -> User:
    return request.user  # type: ignore[return-value]


# --- review list -------------------------------------------------------------------------------
@require_role(Role.OWNER)
@require_GET
def review_list(request: HttpRequest) -> HttpResponse:
    page, rows = selectors.review_page(request.GET.get("page"))
    base = reverse("portal:payments_review")
    pager = {
        "show": page.paginator.num_pages > 1,
        "prev": f"{base}?page={page.previous_page_number()}" if page.has_previous() else "",
        "next": f"{base}?page={page.next_page_number()}" if page.has_next() else "",
        "items": [
            {
                "number": n,
                "url": "" if n == page.paginator.ELLIPSIS else f"{base}?page={n}",
                "current": n == page.number,
            }
            for n in page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
        ],
        "first": page.start_index(),
        "last": page.end_index(),
        "total": page.paginator.count,
        "key": "",
    }
    shown = [
        {
            "order": r.order,
            "store": r.order.channel == Channel.STORE,
            "name": order_present.customer_label(r.order),
            "reason": r.reason,
            "balance": r.balance,
        }
        for r in rows
    ]
    response = render(request, "portal/payments/review.html", {"rows": shown, "pager": pager})
    return protect(response, form=False)


# --- order money panel -------------------------------------------------------------------------
def _fail(request: HttpRequest, exc: OrderError) -> None:
    """Show a service refusal. A permission error is a 403 (never a message)."""
    if isinstance(exc, PermissionDeniedError):
        raise PermissionDenied
    if isinstance(exc, StaleOrder):
        # the default text means "the page is older than the ledger"; the other one is "this key
        # was already used" (a double tap or a replay): both wrote nothing
        if exc.reasons and str(exc.reasons[0]) != str(StaleOrder().reasons[0]):
            messages.error(request, translate(exc.reasons[0]))
        else:
            messages.error(request, _("The order changed. Reopen the page and check the amounts."))
        return
    if isinstance(exc, ValidationFailed) and exc.errors:
        for texts in exc.errors.values():
            for text in texts:
                messages.error(request, translate(text))
        return
    messages.error(request, translate(exc.reasons[0]) if exc.reasons else _("Not allowed now."))


def _form_errors(request: HttpRequest, errors: dict[str, Any]) -> None:
    for texts in errors.values():
        for text in texts:
            messages.error(request, str(text))


def _do_refund(request: HttpRequest, order: Order) -> None:
    form = RefundForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form.errors)
        return
    data = form.cleaned_data
    try:
        attempt = refunds.start_refund(
            order,
            data["capture"],
            data["amount"],
            data["reason"],
            actor=_user(request),
            note=data["note"],
            expected_balance=data["expected_balance"],
            expected_paid=data["expected_paid"],
            expected_row_left=data["expected_row_left"],
            form_key=data["form_key"],
        )
    except OrderError as exc:
        _fail(request, exc)
        return
    if attempt.status == RefundStatus.COMPLETED:
        messages.success(request, _("The refund was completed."))
    elif attempt.status == RefundStatus.PENDING:
        messages.info(request, _("The refund was sent. PayPal has not confirmed it yet."))
    else:
        messages.error(request, _("PayPal did not make the refund."))


def _do_clear(request: HttpRequest, order: Order) -> None:
    form = ClearReviewForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form.errors)
        return
    try:
        review.clear_review(
            order,
            actor=_user(request),
            reason=form.cleaned_data["reason"],
            expected_flag_event_id=form.cleaned_data["expected_flag_event_id"],
        )
    except OrderError as exc:
        _fail(request, exc)
        return
    messages.success(request, _("The review flag was cleared."))


def _do_classify(request: HttpRequest, order: Order) -> None:
    form = ClassifyForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form.errors)
        return
    payment_id = form.cleaned_data["payment"]
    if not order.payments.filter(pk=payment_id).exists():
        raise Http404
    try:
        gate.classify_dashboard_refund(
            payment_id, reason=form.cleaned_data["reason"], actor=_user(request)
        )
    except OrderError as exc:
        _fail(request, exc)
        return
    messages.success(request, _("The PayPal refund was classified."))


def _do_release_unknown(request: HttpRequest, order: Order) -> None:
    form = ReleaseUnknownForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form.errors)
        return
    attempt_id = form.cleaned_data["refund_attempt"]
    if not selectors.order_has_refund_attempt(order, attempt_id):
        raise Http404
    try:
        refunds.release_unknown_refund(attempt_id, actor=_user(request))
    except OrderError as exc:
        _fail(request, exc)
        return
    messages.success(request, _("The refund was marked as not made."))


def _do_credit(request: HttpRequest, order: Order) -> None:
    form = CreditForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form.errors)
        return
    data = form.cleaned_data
    try:
        ledger.record_credit(
            order,
            amount=data["amount"],
            reason=data["reason"],
            actor=_user(request),
            expected_balance=data["expected_balance"],
            expected_paid=data["expected_paid"],
            form_key=data["form_key"],
        )
    except OrderError as exc:
        _fail(request, exc)
        return
    messages.success(request, _("The credit was recorded."))


def _payment_of(order: Order, payment_id: int) -> None:
    if not order.payments.filter(pk=payment_id).exists():
        raise Http404


def _do_manual_refund(request: HttpRequest, order: Order) -> None:
    form = ManualRefundForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form.errors)
        return
    data = form.cleaned_data
    _payment_of(order, data["payment"])
    try:
        ledger.record_manual_refund(
            data["payment"],
            amount=data["amount"],
            reason=data["reason"],
            reason_code=data["reason_code"],
            actor=_user(request),
            expected_balance=data["expected_balance"],
            expected_paid=data["expected_paid"],
            expected_row_left=data["expected_row_left"],
            form_key=data["form_key"],
        )
    except OrderError as exc:
        _fail(request, exc)
        return
    messages.success(request, _("The refund was recorded."))


def _do_reverse(request: HttpRequest, order: Order) -> None:
    form = ReverseForm(request.POST)
    if not form.is_valid():
        _form_errors(request, form.errors)
        return
    data = form.cleaned_data
    _payment_of(order, data["payment"])
    try:
        ledger.reverse_staff_payment(
            data["payment"],
            amount=data["amount"],
            reason=data["reason"],
            actor=_user(request),
            expected_balance=data["expected_balance"],
            expected_paid=data["expected_paid"],
            expected_row_left=data["expected_row_left"],
            form_key=data["form_key"],
        )
    except OrderError as exc:
        _fail(request, exc)
        return
    messages.success(request, _("The payment was reversed."))


ACTIONS: dict[str, Callable[[HttpRequest, Order], None]] = {
    "credit": _do_credit,
    "manual_refund": _do_manual_refund,
    "reverse": _do_reverse,
    "refund": _do_refund,
    "clear": _do_clear,
    "classify": _do_classify,
    "release_unknown": _do_release_unknown,
}


@require_role(Role.OWNER)
@password_first
@require_GET
@never_cache
def order_money_open(request: HttpRequest, number: str) -> HttpResponse:
    """The review list's link: only the password opens in the dialog, then the money page itself
    loads, once and normally (a gated money page is never swapped in, D0011)."""
    url = reverse("portal:payments_order", kwargs={"number": _get_order(number).number})
    if not in_modal(request):
        return see_other(url)
    response = HttpResponse(status=204)
    response["HX-Redirect"] = url
    return response


@require_role(Role.OWNER)
@password_first  # no `allow_get`: the password comes BEFORE the form (plan-008 R2)
@require_http_methods(["GET", "POST"])
@never_cache
def order_money(request: HttpRequest, number: str) -> HttpResponse:
    order = _get_order(number)
    modal = in_modal(request)
    if request.method == "POST":
        handler = ACTIONS.get(request.POST.get("action", ""))
        # allauth replays an abandoned POST after a later password: refuse an old page (M1)
        if not formage.is_fresh(FORM_SCOPE, request.POST.get("issued", ""), order.number, request):
            messages.error(request, str(formage.TOO_OLD))
        elif handler is None:
            messages.error(request, _("Choose what to do."))
        else:
            handler(request, order)
        url = reverse("portal:payments_order", kwargs={"number": order.number})
        # in the dialog the panel comes back with the result; `done`: the order behind it is old now
        return see_other(f"{url}?modal=1&done=1" if modal else url)
    panel = selectors.money_panel(order)
    for credit in panel.credits:
        if credit.reason == "return":  # written by a return refund; shown, never saved
            credit.reason = str(REASON_LABELS["return"])
    refund_rows = [
        {
            "choice": c,
            "options": [(r, REASON_LABELS[r], limit) for r, limit in c.limits.items()],
        }
        for c in panel.choices
    ]
    # One fresh one-time key per form instance, on every GET (S04): two forms never share one.
    for item in refund_rows:
        item["form_key"] = uuid4()
    manual_forms = [
        {
            "row": m,
            "refund_key": uuid4(),
            "reverse_key": uuid4(),
            "options": [
                (code, MANUAL_CODE_LABELS[code], limit)
                for code, limit in present.manual_limits(panel, m.row_left).items()
            ],
        }
        for m in panel.manual_rows
    ]
    step = present.next_step(panel)
    manual_ready = not step.busy and any(item["options"] for item in manual_forms)
    # the form that gives the money back is open when money has to go back; the others are folded
    paypal_ready = any(item["options"] for item in refund_rows)
    response = render(
        request,
        "portal/payments/_order_modal.html" if modal else "portal/payments/order.html",
        {
            "modal": modal,
            "done": modal and "done" in request.GET,
            "status_label": order_texts.status_label(order.status),
            "panel": panel,
            "order": order,
            "refund_rows": refund_rows,
            "reason_labels": REASON_LABELS,
            "clear_form": ClearReviewForm(),
            "credit_key": uuid4(),
            "issued": formage.issue(FORM_SCOPE, order.number),
            "flag_event_id": latest_flag_event_id(order),
            "manual_forms": manual_forms,
            "manual_ready": manual_ready,
            "step": step,
            "open_paypal": step.gives_back and paypal_ready,
            "open_manual": step.gives_back and not paypal_ready,
            "has_actions": bool(refund_rows or manual_forms or panel.can_credit),
            "quick": QUICK_REASONS,
        },
    )
    response["Referrer-Policy"] = "same-origin"
    return response


# --- QR collect --------------------------------------------------------------------------------
def pay_url(request: HttpRequest, order: Order, token: str) -> str:
    """Absolute storefront pay link `/<lang>/order/<number>/pay/?p=<token>`."""
    with translation.override(order.language):
        path = reverse("storefront:order_pay", kwargs={"number": order.number})
    path = f"{path}?p={token}"
    # The customer pays on the shop, never on the portal's address. On one shared address: the
    # address in use (a phone test on the LAN).
    return shop_url(path) if split_enabled() else request.build_absolute_uri(path)


def _collect_response(
    request: HttpRequest, order: Order, template: str, context: dict[str, Any], status: int = 200
) -> HttpResponse:
    b = balance(order)
    response = render(
        request,
        template,
        {
            "order": order,
            "amount": b.balance,
            "poll_seconds": POLL_SECONDS,
            "status_url": reverse(
                "portal:payments_collect_status", kwargs={"number": order.number}
            ),
            "collect_url": reverse("portal:payments_collect", kwargs={"number": order.number}),
            **context,
        },
        status=status,
    )
    # `same-origin`, not `no-referrer`: under `no-referrer` browsers post the "Show QR" / "New QR"
    # forms with `Origin: null` and Django's CSRF origin check refuses them (403). The page URL
    # carries no token (the raw token is only in the body), and other sites still get no Referer.
    response["Referrer-Policy"] = "same-origin"
    return response


@require_role(*STAFF_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
def collect(request: HttpRequest, number: str) -> HttpResponse:
    """GET never changes anything: it shows the "Show QR" button. The token is issued on POST and
    its raw value lives only in that one response."""
    order = _get_order(number)
    context: dict[str, Any] = {"state": selectors.collect_state(order), "qr": "", "link": ""}
    status = 200
    if context["state"] == "closed":
        status = 409
    if request.method == "POST":
        try:
            token = issue_pay_token(order, actor=_user(request))
        except PermissionDeniedError as exc:
            raise PermissionDenied from exc
        except OrderError as exc:
            messages.error(request, translate(exc.reasons[0]) if exc.reasons else _("Not allowed."))
            context["state"] = "closed"
            status = 409
        else:
            order.refresh_from_db()
            link = pay_url(request, order, token)
            context.update(state="waiting", qr=qr_svg(link), link=link, issued=True)
            status = 200
    return _collect_response(request, order, "portal/payments/collect.html", context, status)


def qr_svg(link: str) -> str:
    import segno

    code = segno.make(link, error="m", micro=False)
    # `omitsize`: no width / height attributes, so CSS sizes it (the CSP blocks style attributes).
    return code.svg_inline(scale=1, border=2, omitsize=True, dark="#000", light="#fff", title="QR")


@require_role(*STAFF_ROLES)
@require_GET
@never_cache
def collect_status(request: HttpRequest, number: str) -> HttpResponse:
    """HTMX poll partial: waiting / paid / expired. When the QR is no longer good it also empties
    the QR box (out-of-band swap)."""
    order = _get_order(number)
    state = selectors.collect_state(order)
    return _collect_response(
        request,
        order,
        "portal/payments/_collect_status.html",
        {"state": state, "oob": state != "waiting"},
    )
