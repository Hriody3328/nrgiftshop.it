"""The steps of a return: approve, reject, receive and check, close. Each calls one service of
`apps.orders`, which re-checks role, status and counts under the order lock. A success answers 303
to the return; bad input 422; a status that moved on 409."""

from typing import Any

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.orders import return_selectors
from apps.orders.errors import OrderError, ValidationFailed
from apps.orders.models import ReturnReason, ReturnStatus
from apps.orders.services.returns import approve_return, reject_return
from apps.orders.services.returns_receive import receive_return
from apps.orders.services.returns_refund import close_return
from apps.portal.dialogs import go_to, in_modal
from apps.portal.orders import present as order_present
from apps.portal.orders.views import protect, see_other
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from . import forms, present, texts
from .views import banner, is_owner, render_detail, return_id_of, status_of


def _refused(request: HttpRequest, number: str, exc: OrderError) -> HttpResponse:
    status = status_of(exc)
    if in_modal(request):
        messages.error(request, " ".join(banner(exc)))
        return go_to(present.url("return_detail", number))
    return render_detail(request, number, status=status, error_lines=banner(exc))


def _done(request: HttpRequest, number: str, message: str) -> HttpResponse:
    messages.success(request, message)
    return _to_detail(request, number)


def _to_detail(request: HttpRequest, number: str) -> HttpResponse:
    target = present.url("return_detail", number)
    return go_to(target) if in_modal(request) else see_other(target)


def _not_now(request: HttpRequest, number: str) -> HttpResponse:
    """A form page opened for a return that is past that step."""
    messages.error(request, _("This status change is not allowed."))
    return _to_detail(request, number)


@require_role(Role.OWNER)
@require_POST
def return_approve(request: HttpRequest, number: str) -> HttpResponse:
    return_id = return_id_of(number)
    try:
        approve_return(
            return_id,
            actor=order_present.current_user(request),
            expected_status=request.POST.get("expected_status", ""),
        )
    except OrderError as exc:
        return _refused(request, number, exc)
    return _done(request, number, _("Return approved."))


def _reason_page(
    request: HttpRequest,
    number: str,
    spec: dict[str, Any],
    *,
    status_now: str,
    value: str = "",
    error: str = "",
    status: int = 200,
) -> HttpResponse:
    context = {
        **spec,
        "number": number,
        "back_url": present.url("return_detail", number),
        "expected_status": status_now,
        "value": value,
        "error": error,
        "action": request.path,
    }
    page = "_reason_modal.html" if in_modal(request) else "reason.html"
    return protect(render(request, f"portal/returns/{page}", context, status=status))


def _reason_step(
    request: HttpRequest,
    number: str,
    *,
    allowed: tuple[str, ...],
    service: Any,
    spec: dict[str, Any],
    saved: str,
) -> HttpResponse:
    return_id = return_id_of(number)
    current = return_selectors.return_page(number, owner=True)
    if current is None:
        raise Http404("No such return")
    if request.method != "POST":
        if current.row.status not in allowed:
            return _not_now(request, number)
        return _reason_page(request, number, spec, status_now=current.row.status)
    reason = request.POST.get("reason", "")
    expected = request.POST.get("expected_status", "")
    try:
        service(
            return_id,
            actor=order_present.current_user(request),
            reason=reason,
            expected_status=expected,
        )
    except ValidationFailed as exc:
        words = " ".join(banner(exc))
        return _reason_page(
            request,
            number,
            spec,
            status_now=expected,
            value=reason,
            error=words,
            status=status_of(exc),
        )
    except OrderError as exc:
        return _refused(request, number, exc)
    return _done(request, number, saved)


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def return_reject(request: HttpRequest, number: str) -> HttpResponse:
    return _reason_step(
        request,
        number,
        allowed=(ReturnStatus.REQUESTED, ReturnStatus.APPROVED),
        service=reject_return,
        spec={
            "title": _("Reject return"),
            "hint": _("The customer will read this. No personal data here."),
            "button": _("Reject return"),
            "danger": True,
        },
        saved=_("Return rejected."),
    )


@require_role(Role.OWNER)
@require_http_methods(["GET", "POST"])
def return_close(request: HttpRequest, number: str) -> HttpResponse:
    return _reason_step(
        request,
        number,
        allowed=(ReturnStatus.RECEIVED,),
        service=close_return,
        spec={
            "title": _("Close without refund"),
            "hint": _("No money goes back. No personal data here."),
            "button": _("Close return"),
            "danger": True,
        },
        saved=_("Return closed without a refund."),
    )


def _receive_page(
    request: HttpRequest,
    page: return_selectors.ReturnPage,
    *,
    status: int = 200,
    error_lines: Any = (),
    line_errors: dict[int, list[str]] | None = None,
) -> HttpResponse:
    number = page.row.number
    post = request.POST
    rows = []
    damaged = page.row.reason == ReturnReason.DAMAGED  # a careless Save must not restock it
    for line in page.lines:
        rows.append(
            {
                **present.line(line),
                "restock_value": post.get(f"restock_{line.id}", 0 if damaged else line.qty),
                "damaged_value": post.get(f"damaged_{line.id}", line.qty if damaged else 0),
                "errors": (line_errors or {}).get(line.id, []),
            }
        )
    context = {
        "number": number,
        "order_number": page.row.order.number,
        "reason": texts.reason_label(page.row.reason),
        "rows": rows,
        "note": post.get("note", ""),
        "error_lines": list(error_lines),
        "expected_status": page.row.status,
        "action": present.url("return_receive", number),
        "back_url": present.url("return_detail", number),
        "is_owner": is_owner(request),
    }
    return protect(render(request, "portal/returns/receive.html", context, status=status))


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def return_receive(request: HttpRequest, number: str) -> HttpResponse:
    return_id = return_id_of(number)
    page = return_selectors.return_page(number, owner=is_owner(request))
    if page is None:
        raise Http404("No such return")
    if request.method != "POST":
        if page.row.status != ReturnStatus.APPROVED:
            return _not_now(request, number)
        return _receive_page(request, page)

    was_received = page.row.received_at is not None
    counts, bad = forms.read_counts(request.POST, [ln.id for ln in page.lines])
    if bad:
        wrong = {line_id: [_("Enter a whole number.")] for line_id in bad}
        return _receive_page(
            request,
            page,
            status=422,
            error_lines=[_("Check the marked lines.")],
            line_errors=wrong,
        )
    try:
        receive_return(
            return_id,
            actor=order_present.current_user(request),
            counts=counts,
            note=request.POST.get("note", ""),
            expected_status=request.POST.get("expected_status", ""),
        )
    except ValidationFailed as exc:
        by_line: dict[int, list[str]] = {}
        rest: list[str] = []
        for key, items in exc.errors.items():
            words = [translate(m) for m in items]
            parts = key.split(".")
            if len(parts) == 3 and parts[1].isdigit():
                by_line.setdefault(int(parts[1]), []).extend(words)
            else:
                rest.extend(words)
        return _receive_page(
            request,
            page,
            status=status_of(exc),
            error_lines=rest or [_("Check the marked lines.")],
            line_errors=by_line,
        )
    except OrderError as exc:
        return _refused(request, number, exc)
    if was_received:
        messages.info(request, _("Already saved."))
        return see_other(present.url("return_detail", number))
    if request.POST.get("next") == "refund" and is_owner(request):
        messages.success(request, _("Return received and checked."))
        refund = present.url("return_refund", number)  # its own gate asks the password
        if request.headers.get("HX-Boosted"):
            # a page of another shell: one normal load, so the message is not used up on the way
            response = HttpResponse(status=204)
            response["HX-Redirect"] = refund
            return protect(response)
        return see_other(refund)
    return _done(request, number, _("Return received and checked."))
