"""Adjustments (F8), owner only: the list of past adjustments, the form with its three modes
(count, add, remove) and the product picker the damaged screens share.

Thin: the form checks shape, `apps.stock.services.adjustments` owns the rules, the locks, the
stale `expected_on_hand` check and the audit row. Every page here is owner-only; a staff member
gets 403 from `require_role` and again from the service (S1, S4).
"""

from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.shop.selectors import get_settings
from apps.stock.errors import (
    AlreadySavedError,
    PermissionDeniedError,
    ShortStockError,
    StaleEditError,
    StockError,
    ValidationFailed,
)
from apps.stock.selectors import adjustments as selectors
from apps.stock.selectors import purchases as purchase_selectors
from apps.stock.selectors import stock as stock_selectors
from apps.stock.services.adjustments import adjust_stock

from . import texts
from .forms import clean_q, int_or_none, today
from .forms_adjust import AdjustForm
from .pager import numbered_pager, paginate, query_string
from .present import banner, current_user, dress, status_for
from .views_purchases import _find_groups, _with_query

OWNER = (Role.OWNER,)
# the list's filter cards: (show, label, icon); "" is All
ADJUSTMENT_CHIPS = (
    ("", gettext_lazy("All"), "layers"),
    ("added", gettext_lazy("Added"), "plus"),
    ("removed", gettext_lazy("Removed"), "close"),
    ("month", gettext_lazy("This month"), "clock"),
)
PICK_TARGETS = {"adjust": "portal:adjustment_new", "damaged": "portal:damaged_new"}


def short_lines(exc: StockError) -> list[str]:
    """Banner lines of a stock error; a short-stock error also says how many units are free."""
    lines = banner(exc)
    if isinstance(exc, ShortStockError):
        lines.append(
            ngettext(
                "Only %(n)d unit is free to take.",
                "Only %(n)d units are free to take.",
                exc.available,
            )
            % {"n": exc.available}
        )
    return lines


def put_service_errors(form: Any, errors: dict[str, list[str]]) -> list[str]:
    """Service errors next to their fields (translated); the rest become banner lines."""
    lines: list[str] = []
    for key, messages_ in errors.items():
        for message in messages_:
            text = texts.translate(message)
            if key in form.fields:
                form.add_error(key, text)
            else:
                lines.append(text)
    return lines


def variant_view(variant_id: int | None) -> dict[str, Any] | None:
    """The numbers of the picked variant for the page header (None when nothing is picked)."""
    if variant_id is None:
        return None
    card = stock_selectors.stock_card(variant_id)
    if card is None:
        raise Http404("No such variant")
    view = dress(
        {
            "variant_id": card.variant_id,
            "product_id": card.product_id,
            "sku": card.sku,
            "name_it": card.name_it,
            "name_en": card.name_en,
            "v1_it": card.v1_it,
            "v1_en": card.v1_en,
            "v2_it": card.v2_it,
            "v2_en": card.v2_en,
            "thumb": card.thumb,
        }
    )
    view.update(
        on_hand=card.on_hand,
        reserved=card.reserved,
        damaged=card.damaged,
        available=card.available,
    )
    return view


# ---- product picker (find sheet of the owner screens) -------------------------------------------


@require_role(*OWNER)
@require_GET
def stock_pick(request: HttpRequest) -> HttpResponse:
    """Fragment of the find sheet: variants that match `q`, each a link to the target page with
    `?variant=<id>` and its stock now (on hand, reserved). `to` is `adjust` or `damaged`."""
    target = PICK_TARGETS.get(request.GET.get("to", ""))
    if target is None:
        raise Http404("Unknown target")
    q = clean_q(request.GET.get("q"), 60)
    if len(q) < 2:
        mode, rows = "short", []
    else:
        found = list(purchase_selectors.find_variants(q, 20))
        counts = stock_selectors.stock_counts(row["variant_id"] for row in found)
        empty = {"on_hand": 0, "reserved": 0, "available": 0}
        for row in found:
            row.update(counts.get(row["variant_id"], empty))
        mode, rows = ("results" if found else "none"), found
    context = {"mode": mode, "groups": _find_groups(rows), "base_url": reverse(target)}
    return render(request, "portal/stock/_pick.html", context)


# ---- list ---------------------------------------------------------------------------------------


@require_role(*OWNER)
@require_GET
def adjustment_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    q = clean_q(request.GET.get("q"))
    show = request.GET.get("show", "")
    if show not in selectors.ADJUSTMENT_SHOWS:
        show = ""
    day = today()
    page, per_page = paginate(
        user, selectors.adjustment_list(q, show, day), "adjustments", request.GET.get("page")
    )
    rows = []
    for raw in page.object_list:
        row = dress(raw)
        row["kind_label"] = texts.kind_label(row["kind"])
        row["reason_label"] = texts.reason_label(row["reason"])
        row["key"] = str(row["batch"])
        rows.append(row)
    list_url = reverse("portal:adjustment_list")
    base = {"q": q, "show": show}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    counts = selectors.adjustment_counts(q, today=day)
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": counts.get(value or "all", 0),
            "url": _with_query(list_url, query_string(base, show=value)),
            "on": show == value,
        }
        for value, label, icon in ADJUSTMENT_CHIPS
    ]
    context = {
        "rows": rows,
        "page": page,
        "pager": numbered_pager(
            page, link, key="adjustments", per_page=per_page, next_url=link(None)
        ),
        "list_url": list_url,
        "q": q,
        "show": show,
        "chips": chips,
        "has_filters": bool(q or show),
    }
    return render(request, "portal/adjustments/list.html", context)


# ---- new ----------------------------------------------------------------------------------------


@require_role(*OWNER)
@require_http_methods(["GET", "POST"])
def adjustment_new(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    template = "portal/adjustments/form.html"
    source = request.POST if request.method == "POST" else request.GET
    variant_id = int_or_none(source.get("variant"))
    picked = variant_view(variant_id)
    action = reverse("portal:adjustment_new")
    # only a cost in the CURRENT IVA mode is shown or prefilled (costs of both modes never mix)
    last = (
        purchase_selectors.last_unit_cost(
            variant_id, includes_vat=get_settings().purchase_rates_include_vat
        )
        if variant_id
        else None
    )

    def reply(form: AdjustForm, status: int = 200, **extra: Any) -> HttpResponse:
        context = {
            "form": form,
            "v": picked,
            "mode": form["mode"].value() or "count",
            "last_cost": last,
            "action": action,
            "back_url": reverse("portal:adjustment_list"),
            "reload_url": f"{action}?variant={variant_id}" if variant_id else action,
            "pick_to": "adjust",
            "error_lines": [],
            "stale": False,
            **extra,
        }
        return render(request, template, context, status=status)

    if request.method != "POST":
        initial: dict[str, Any] = {"mode": "count", "batch": uuid4()}
        if picked:
            initial.update(variant=picked["variant_id"], expected_on_hand=picked["on_hand"])
            if last:
                initial["unit_cost"] = last.unit_cost
        return reply(AdjustForm(initial=initial))

    form = AdjustForm(request.POST)
    if picked is None:
        return reply(form, 422, error_lines=[_("Choose a product.")])
    if not form.is_valid():
        return reply(form, 422)
    try:
        adjust_stock(actor=user, **form.service_kwargs())
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except AlreadySavedError:
        messages.info(request, _("Already saved."))
        return redirect("portal:adjustment_list")
    except ValidationFailed as exc:
        return reply(form, 422, error_lines=put_service_errors(form, exc.errors))
    except StockError as exc:
        return reply(
            form,
            status_for(exc),
            error_lines=short_lines(exc),
            stale=isinstance(exc, StaleEditError),
        )
    messages.success(request, _("Stock adjusted."))
    return redirect("portal:adjustment_list")
