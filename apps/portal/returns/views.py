"""Returns list and one return (plan-012 slice A). Thin: the selectors read, `apps.orders`
services own every rule, `present` shapes. Cost and refund money reach the owner's pages only.
Every response is `protect()`ed (never cached)."""

from collections.abc import Sequence

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.orders import return_selectors
from apps.orders.errors import (
    OrderError,
    PermissionDeniedError,
    ReturnNotFound,
    ValidationFailed,
)
from apps.orders.models import CustomerReturn
from apps.portal.orders import present as order_present
from apps.portal.orders.views import protect
from apps.portal.stock.pager import numbered_pager, query_string
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from . import present, texts

Q_MAX = 100


def is_owner(request: HttpRequest) -> bool:
    return order_present.role_of(request) == Role.OWNER


def status_of(exc: OrderError) -> int:
    """403 / 404 are raised (never a page); 422 bad input, 409 everything else."""
    if isinstance(exc, PermissionDeniedError):
        raise PermissionDenied from exc
    if isinstance(exc, ReturnNotFound):
        raise Http404("No such return") from exc
    return 422 if isinstance(exc, ValidationFailed) else 409


def banner(exc: OrderError) -> list[str]:
    if isinstance(exc, ValidationFailed) and exc.errors:
        return [translate(m) for items in exc.errors.values() for m in items]
    return [translate(r) for r in exc.reasons] or [_("Not allowed now.")]


def return_id_of(number: str) -> int:
    found = CustomerReturn.objects.filter(number=number).values_list("pk", flat=True).first()
    if found is None:
        raise Http404("No such return")
    return int(found)


_OPEN_PARTS = ("pending", "failed")


def render_detail(
    request: HttpRequest,
    number: str,
    *,
    status: int = 200,
    error_lines: Sequence[str] = (),
) -> HttpResponse:
    owner = is_owner(request)
    page = return_selectors.return_page(number, owner=owner)
    if page is None:
        raise Http404("No such return")
    states: dict[int, str] = {}
    unsent: frozenset[int] = frozenset()
    if owner and page.parts:
        # Owner branch only: a pending PayPal part that never reached PayPal gets "Send again".
        from apps.payments import selectors as payment_selectors

        paypal = [p for p in page.parts if p.kind == "paypal" and p.status in _OPEN_PARTS]
        states = payment_selectors.return_part_states([p.id for p in paypal])
        unsent = frozenset(p.id for p in paypal if p.status == "pending" and p.id not in states)
    context = present.detail(page, owner=owner, states=states, unsent=unsent)
    context["error_lines"] = list(error_lines)
    context["costs"] = None
    if owner and page.row.received_at is not None:
        # Owner branch only: cost never reaches a staff page.
        from apps.orders import owner_selectors

        context["costs"] = owner_selectors.return_costs_with_cost(page.row.pk)
    response = render(request, "portal/returns/detail.html", context, status=status)
    if status != 200:  # a refused step: the address bar keeps the return's own page
        response["HX-Replace-Url"] = present.url("return_detail", number)
    return protect(response)


@require_role(*PORTAL_ROLES)
@require_GET
def return_list(request: HttpRequest) -> HttpResponse:
    owner = is_owner(request)
    status_key = request.GET.get("status", "")
    if status_key not in return_selectors.STATUS_KEYS:
        status_key = "open"
    q = request.GET.get("q", "").replace("\x00", "").strip()[:Q_MAX]
    channel = request.GET.get("ch", "")
    if channel not in {key for key, _label, _icon in texts.CHANNELS}:
        channel = ""
    page = return_selectors.return_list(
        status_key, q, request.GET.get("page"), owner=owner, channel=channel
    )
    list_url = reverse("portal:return_list")
    params = {"status": "" if status_key == "open" else status_key, "ch": channel, "q": q}

    def link(number: int | None) -> str:
        query = query_string(params, page=number)
        return f"{list_url}?{query}" if query else list_url

    def address(**changes: str) -> str:
        query = query_string(params, **changes)
        return f"{list_url}?{query}" if query else list_url

    filtered = bool(q or channel or status_key != "open")
    rows = [present.list_row(r, owner=owner) for r in page.object_list]
    pager = numbered_pager(
        page, link, key="", per_page=return_selectors.PER_PAGE, next_url=link(None)
    )
    if "?" not in pager["page_url"]:
        pager["page_url"] += "?"  # the phone scroll window appends "&page=N"
    counts = return_selectors.status_counts(q, channel)
    context = {
        "rows": rows,
        "count": page.paginator.count,
        "pager": pager,
        "chips": [
            {
                "key": key,
                "label": label,
                "icon": icon,
                "count": counts[key],
                "on": key == status_key,
                "url": address(status=key),
            }
            for key, label, icon in texts.CHIPS
        ],
        "segments": [
            {"key": key, "label": label, "icon": icon, "on": key == channel, "url": address(ch=key)}
            for key, label, icon in texts.CHANNELS
        ],
        "channel": channel,
        "status_key": status_key,
        "q": q,
        "filtered": filtered,
        # only an empty, unfiltered list asks whether there was ever a return
        "any_returns": bool(rows or filtered) or CustomerReturn.objects.exists(),
        "is_owner": owner,
        "list_url": list_url,
    }
    return protect(render(request, "portal/returns/list.html", context), form=False)


@require_role(*PORTAL_ROLES)
@require_GET
def return_detail(request: HttpRequest, number: str) -> HttpResponse:
    return render_detail(request, number)
