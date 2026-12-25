"""Stock list, stock card, all movements and the rows-per-page preference (F5, F6).

Thin: parse input, call the stock selectors, render. Cost columns come only from the `*_with_cost`
selectors and only for the owner (S2); staff never get them, so no template can leak one."""

from dataclasses import asdict
from decimal import Decimal
from typing import Any

from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue import selectors as catalogue_selectors
from apps.portal import services as portal_services
from apps.portal.services import InvalidPreferenceError
from apps.stock.selectors import stock as stock_selectors

from . import rates, texts
from .forms import clean_q, int_or_none
from .pager import numbered_pager, paginate, query_string
from .present import current_user, dress, is_owner, label_of

PORTAL_ROLES = (Role.OWNER, Role.STAFF)
PREF_LISTS = {
    "stock": "portal:stock_list",
    "purchases": "portal:purchase_list",
    "suppliers": "portal:supplier_list",
    "adjustments": "portal:adjustment_list",
    "damaged": "portal:damaged_list",
    "purchase_returns": "portal:purchase_return_list",
    "customers": "portal:customers",
}
OWNER_PREF_KEYS = {"adjustments", "purchase_returns"}
CARD_LOTS = 30
CARD_MOVES = 20
MOVES_PER_PAGE = 50
# The status cards above the list: (show value, label, icon). Each card carries its row count.
CHIPS = (
    ("", _lazy("All"), "layers"),
    ("low", _lazy("Low"), "alert"),
    ("out", _lazy("Sold out"), "close"),
    ("never", _lazy("Never stocked"), "clock"),
)
OWNER_CHIPS = (("rate_up", _lazy("Rate up"), "trend"),)


@require_role(*PORTAL_ROLES)
@require_GET
def stock_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    owner = is_owner(request)
    q = clean_q(request.GET.get("q"))
    category = int_or_none(request.GET.get("cat"))
    show, sort = stock_selectors.clean_stock_params(
        user, request.GET.get("show", ""), request.GET.get("sort", "name")
    )
    select = stock_selectors.stock_list_with_cost if owner else stock_selectors.stock_list
    qs = select(q=q, category=category, show=show, sort=sort)
    jumps = rates.recent_jumps() if owner else {}  # owner only: costs and rate changes (S2)
    if owner and show == "rate_up":
        qs = qs.filter(pk__in=list(jumps))
    page, per_page = paginate(user, qs, "stock", request.GET.get("page"))
    rows = [dress(r) for r in stock_selectors.add_state(page.object_list)]
    for row in rows:
        row["rate_jump"] = jumps.get(row["variant_id"])
    list_url = reverse("portal:stock_list")
    base = {"q": q, "cat": category, "show": show, "sort": sort if sort != "name" else ""}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    pager = numbered_pager(
        page, link, key="stock", per_page=per_page, next_url=f"{list_url}?{query_string(base)}"
    )
    counts = stock_selectors.stock_show_counts(
        q=q, category=category, rate_up_ids=list(jumps) if owner else None
    )
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": counts.get(value or "all", 0),
            "url": f"{list_url}?{query_string(base, show=value)}",
            "on": show == value,
        }
        for value, label, icon in (*CHIPS, *(OWNER_CHIPS if owner else ()))
    ]
    context: dict[str, Any] = {
        "rows": rows,
        "page": page,
        "pager": pager,
        "chips": chips,
        "q": q,
        "cat": category,
        "show": show,
        "sort": sort,
        "categories": catalogue_selectors.term_list("category"),
        "has_filters": bool(q or category or show),
        "is_owner": owner,
        "totals": stock_selectors.stock_totals_with_cost() if owner else None,
        "list_url": list_url,
    }
    return render(request, "portal/stock/list.html", context)


def render_card(
    request: HttpRequest,
    variant_id: int,
    *,
    status: int = 200,
    rate: dict[str, Any] | None = None,
) -> HttpResponse:
    """The stock card page. The owner also gets the rate panel (`rate` carries a failed Apply)."""
    owner = is_owner(request)
    card = stock_selectors.stock_card(variant_id)
    if card is None:
        raise Http404("No such variant")
    view = dress(asdict(card))
    view["siblings"] = [{**s, "label": label_of(s) or s["sku"]} for s in view["siblings"]]
    lots_qs = (stock_selectors.lots_with_cost if owner else stock_selectors.lots_public)(variant_id)
    moves_qs = (stock_selectors.movements_with_notes if owner else stock_selectors.movements)(
        variant_id
    )
    value = (
        stock_selectors.stock_values_with_cost([variant_id]).get(variant_id, Decimal("0.00"))
        if owner
        else None
    )
    context = {
        "card": view,
        "value": value,
        "lots": list(lots_qs[:CARD_LOTS]),
        "moves": _moves(moves_qs[:CARD_MOVES]),
        "is_owner": owner,
        "rate": (rate or rates.panel(variant_id)) if owner else None,
        "product_url": reverse("portal:product_edit", kwargs={"product_id": card.product_id}),
        "moves_url": reverse("portal:stock_moves", kwargs={"variant_id": variant_id}),
        "price_url": reverse("portal:stock_price", kwargs={"variant_id": variant_id}),
    }
    return render(request, "portal/stock/card.html", context, status=status)


@require_role(*PORTAL_ROLES)
@require_GET
def stock_card(request: HttpRequest, variant_id: int) -> HttpResponse:
    return render_card(request, variant_id)


def _moves(rows: Any) -> list[dict[str, Any]]:
    return [{**r, "label": texts.kind_label(r["kind"])} for r in rows]


@require_role(*PORTAL_ROLES)
@require_GET
def stock_moves(request: HttpRequest, variant_id: int) -> HttpResponse:
    owner = is_owner(request)
    card = stock_selectors.stock_card(variant_id)
    if card is None:
        raise Http404("No such variant")
    qs = (stock_selectors.movements_with_notes if owner else stock_selectors.movements)(variant_id)
    page = Paginator(qs, MOVES_PER_PAGE).get_page(request.GET.get("page"))
    url = reverse("portal:stock_moves", kwargs={"variant_id": variant_id})

    def link(number: int | None) -> str:
        return f"{url}?page={number}" if number else url

    pager = numbered_pager(page, link, key="", per_page=MOVES_PER_PAGE, next_url=url)
    context = {
        "card": dress(asdict(card)),
        "moves": _moves(page.object_list),
        "pager": pager,
        "is_owner": owner,
        "card_url": reverse("portal:stock_card", kwargs={"variant_id": variant_id}),
    }
    return render(request, "portal/stock/moves.html", context)


@require_role(*PORTAL_ROLES)
@require_POST
def stock_per_page_pref(request: HttpRequest) -> HttpResponse:
    """Remember the rows per page of the stock, purchases or suppliers list; back to page 1."""
    key = request.POST.get("key", "")
    if key not in PREF_LISTS or (key in OWNER_PREF_KEYS and not is_owner(request)):
        return HttpResponseBadRequest("Unknown list.")
    try:
        portal_services.set_preference(
            current_user(request), f"{key}.per_page", request.POST.get("per_page", "")
        )
    except InvalidPreferenceError:
        return HttpResponseBadRequest("Unknown page size.")
    fallback = reverse(PREF_LISTS[key])
    target = request.POST.get("next", "")
    if not (
        target
        and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        )
    ):
        target = fallback
    return redirect(target)
