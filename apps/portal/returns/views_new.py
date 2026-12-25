"""New return (plan-012 URL contract `return_new`): find a delivered order, pick the units and a
reason, save. `create_return` owns the rules; this page only says in advance what it will refuse
(window, not returnable)."""

from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.permissions import require_role
from apps.orders import return_selectors
from apps.orders.errors import DuplicateEntry, OrderError, ValidationFailed
from apps.orders.models import Order
from apps.orders.services.returns import RETURNABLE_STATUSES, LineAsk, create_return
from apps.portal.orders import present as order_present
from apps.portal.orders.views import protect, see_other
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES
from apps.shop import selectors as shop_selectors

from . import forms, present, texts
from .views import banner, is_owner, status_of


def _clean_number(raw: str) -> str:
    return raw.replace("\x00", "").strip().upper()[:40]


def _order_block(
    number: str,
    *,
    owner: bool,
    posted: Any = None,
    errors: dict[int, list[str]] | None = None,
    reason: str = "",
    note: str = "",
    exception_reason: str = "",
    entry_key: str = "",
) -> dict[str, Any]:
    """What the order part of the form shows. `state`: empty, none, done or form."""
    block: dict[str, Any] = {"state": "empty", "order_number": number, "is_owner": owner}
    if not number:
        return block
    order = Order.objects.filter(number=number, status__in=RETURNABLE_STATUSES).first()
    if order is None:
        block["state"] = "none"
        return block
    lines = return_selectors.returnable_lines(order)
    if not any(ln.left for ln in lines):
        block["state"] = "done"
        return block
    outside = return_selectors.is_outside_window(order)
    refused = outside and not owner
    rows = []
    for ln in lines:
        locked = not ln.left or refused or not (ln.returnable or owner)
        value = str(posted.get(f"qty_{ln.order_line_id}", "0")) if posted else "0"
        rows.append(
            {
                "id": ln.order_line_id,
                "name": ln.name,
                "label": ln.label,
                "sku": ln.sku,
                "unit_price": ln.unit_price,
                "left": ln.left,
                "returnable": ln.returnable,
                "locked": locked,
                "value": value,
                "errors": (errors or {}).get(ln.order_line_id, []),
            }
        )
    block.update(
        {
            "state": "form",
            "action": reverse("portal:return_new"),
            "order_url": reverse("portal:order_detail", kwargs={"number": number}),
            "delivered_at": order.delivered_at,
            "window_end": return_selectors.window_end(order),
            "window_days": shop_selectors.get_settings().return_window_days,
            "outside": outside,
            "refused": refused,
            "ask_exception": owner and (outside or any(not r["returnable"] for r in rows)),
            "tax_free": return_selectors.has_live_tax_free(order.pk),
            "rows": rows,
            "reasons": [
                (value, label, value == reason) for value, label in texts.REASON_LABELS.items()
            ],
            "note": note,
            "exception_reason": exception_reason,
            "entry_key": entry_key or str(uuid4()),
        }
    )
    return block


def _page(
    request: HttpRequest, block: dict[str, Any], *, status: int = 200, error_lines: Any = ()
) -> HttpResponse:
    context = {
        "found": block,
        "order_number": block["order_number"],
        "error_lines": list(error_lines),
        "list_url": reverse("portal:return_list"),
    }
    response = render(request, "portal/returns/new.html", context, status=status)
    if status != 200 and block["order_number"]:
        query = urlencode({"order": block["order_number"]})
        response["HX-Replace-Url"] = f"{reverse('portal:return_new')}?{query}"
    return protect(response)


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def return_new(request: HttpRequest) -> HttpResponse:
    owner = is_owner(request)
    if request.method != "POST":
        number = _clean_number(request.GET.get("order", ""))
        return _page(request, _order_block(number, owner=owner))

    form = forms.NewReturnForm(request.POST)
    asked, bad = forms.read_quantities(request.POST)
    number = _clean_number(request.POST.get("order", ""))

    def reply(status: int, lines: list[str], **over: Any) -> HttpResponse:
        over.setdefault("entry_key", request.POST.get("entry_key", ""))
        block = _order_block(
            number,
            owner=owner,
            posted=request.POST,
            reason=request.POST.get("reason", ""),
            note=request.POST.get("note", ""),
            exception_reason=request.POST.get("exception_reason", ""),
            **over,
        )
        return _page(request, block, status=status, error_lines=lines)

    if not form.is_valid():
        return reply(
            422, [_("The form is incomplete. Reload the page and try again.")], entry_key=""
        )
    order_id = Order.objects.filter(number=number).values_list("pk", flat=True).first()
    if order_id is None:
        return reply(422, [_("No delivered order with this number.")])
    if bad:
        wrong = {line_id: [_("Enter a whole number.")] for line_id in bad}
        return reply(422, [_("Check the marked lines.")], errors=wrong)
    if not asked:
        return reply(422, [_("Choose at least one item to return.")])
    data = form.cleaned_data
    line_ids = list(asked)
    try:
        ret, created = create_return(
            actor=order_present.current_user(request),
            entry_key=data["entry_key"],
            order_id=order_id,
            lines=[LineAsk(line_id, asked[line_id]) for line_id in line_ids],
            reason=data["reason"],
            note=data["note"],
            exception_reason=data["exception_reason"],
        )
    except ValidationFailed as exc:
        by_line, rest = _line_errors(exc, line_ids)
        return reply(status_of(exc), rest or [_("Check the marked lines.")], errors=by_line)
    except OrderError as exc:
        status = status_of(exc)
        # a key that belongs to another return must not be posted again
        over = {"entry_key": ""} if isinstance(exc, DuplicateEntry) else {}
        return reply(status, banner(exc), **over)
    target = present.url("return_detail", ret.number)
    if not created:
        messages.info(request, _("Already saved."))
        return see_other(target)
    if ret.status == "requested":
        messages.success(
            request, _("Saved %(number)s. The owner approves it.") % {"number": ret.number}
        )
    else:
        messages.success(request, _("Saved %(number)s.") % {"number": ret.number})
    if getattr(ret, "tax_free_warning", False):
        messages.warning(
            request,
            _("This sale has a Tax Free record. The owner must correct the paper form by hand."),
        )
    return see_other(target)


def _line_errors(
    exc: ValidationFailed, line_ids: list[int]
) -> tuple[dict[int, list[str]], list[str]]:
    """The service names a line by its place in the request (`lines.<i>.qty`)."""
    by_line: dict[int, list[str]] = {}
    rest: list[str] = []
    for key, items in exc.errors.items():
        words = [translate(m) for m in items]
        parts = key.split(".")
        if len(parts) == 3 and parts[1].isdigit() and int(parts[1]) < len(line_ids):
            by_line.setdefault(line_ids[int(parts[1])], []).extend(words)
        else:
            rest.extend(words)
    return by_line, rest


@require_role(*PORTAL_ROLES)
@require_GET
def return_order_lines(request: HttpRequest) -> HttpResponse:
    """The order part of the New return form, swapped in by Find."""
    number = _clean_number(request.GET.get("order", ""))
    if not request.headers.get("HX-Request"):
        query = urlencode({"order": number})
        return protect(redirect(f"{reverse('portal:return_new')}?{query}"), form=False)
    block = _order_block(number, owner=is_owner(request))
    response = render(request, "portal/returns/_order_lines.html", {"found": block})
    response["HX-Replace-Url"] = f"{reverse('portal:return_new')}?{urlencode({'order': number})}"
    return protect(response)
