"""Damaged stock (F9). Staff see the list with quantities only: the cost selectors, the "at risk"
total and every action are owner-only (S2, S4). Mark damaged, write off and repair are
confirm pages with a note and the stale `expected_*` stamp; write off and repair also open in the
list's dialog (`?modal=1`).
"""

from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.stock.errors import (
    AlreadySavedError,
    PermissionDeniedError,
    StaleEditError,
    StockError,
    ValidationFailed,
)
from apps.stock.models import DamagedLot
from apps.stock.selectors import adjustments as selectors
from apps.stock.services import damaged as services

from ..dialogs import go_to, in_modal, page_behind
from .forms import clean_q, int_or_none
from .forms_adjust import DamagedActionForm, MarkDamagedForm
from .pager import numbered_pager, paginate, query_string
from .present import current_user, dress, is_owner, status_for
from .views_adjust import put_service_errors, short_lines, variant_view
from .views_purchases import _with_query

PORTAL_ROLES = (Role.OWNER, Role.STAFF)
OWNER = (Role.OWNER,)
SOURCE_LABELS = {"stock": gettext_lazy("From stock"), "return": gettext_lazy("Customer return")}
# the list's filter cards: (source, label, icon); "" is All
DAMAGED_CHIPS = (
    ("", gettext_lazy("All"), "layers"),
    ("stock", gettext_lazy("From stock"), "stock"),
    ("return", gettext_lazy("Customer return"), "undo"),
)
ACTIONS = {
    "write-off": {
        "title": gettext_lazy("Write off"),
        "ask": gettext_lazy("Write these units off as a loss?"),
        "done": gettext_lazy("Written off."),
        "danger": True,
        "icon": "trash",
        "sum": gettext_lazy("Loss"),
        "reasons": (
            gettext_lazy("Broken"),
            gettext_lazy("Cannot be repaired"),
            gettext_lazy("Parts missing"),
            gettext_lazy("Thrown away"),
        ),
    },
    "repair": {
        "title": gettext_lazy("Repair"),
        "ask": gettext_lazy("Put these repaired units back into their original lot?"),
        "done": gettext_lazy("Repaired: the units are back in stock."),
        "danger": False,
        "icon": "wrench",
        "sum": gettext_lazy("Back in stock"),
        "reasons": (
            gettext_lazy("Repaired"),
            gettext_lazy("Cleaned"),
            gettext_lazy("New packaging"),
            gettext_lazy("It was not damaged"),
        ),
    },
}


# ---- list ---------------------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_GET
def damaged_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    owner = is_owner(request)
    q = clean_q(request.GET.get("q"))
    source = request.GET.get("source", "")
    if source not in selectors.DAMAGED_SOURCES:
        source = ""
    qs = selectors.damaged_list_with_cost(q, source) if owner else selectors.damaged_list(q, source)
    page, per_page = paginate(user, qs, "damaged", request.GET.get("page"))
    rows = []
    for raw in page.object_list:
        row = dress(raw)
        row["source_label"] = str(SOURCE_LABELS.get(row["source"], row["source"]))
        rows.append(row)
    list_url = reverse("portal:damaged_list")
    base = {"q": q, "source": source}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    counts = selectors.damaged_counts(q)
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": counts.get(value or "all", 0),
            "url": _with_query(list_url, query_string(base, source=value)),
            "on": source == value,
        }
        for value, label, icon in DAMAGED_CHIPS
    ]
    context = {
        "rows": rows,
        "page": page,
        "pager": numbered_pager(page, link, key="damaged", per_page=per_page, next_url=link(None)),
        "list_url": list_url,
        "q": q,
        "source": source,
        "chips": chips,
        "units": counts["units"],
        "has_filters": bool(q or source),
        "is_owner": owner,
        "at_risk": selectors.at_risk_total() if owner else None,
    }
    return render(request, "portal/damaged/list.html", context)


# ---- mark damaged -------------------------------------------------------------------------------


@require_role(*OWNER)
@require_http_methods(["GET", "POST"])
def damaged_new(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    template = "portal/damaged/mark.html"
    source = request.POST if request.method == "POST" else request.GET
    variant_id = int_or_none(source.get("variant"))
    picked = variant_view(variant_id)
    action = reverse("portal:damaged_new")

    def reply(form: MarkDamagedForm, status: int = 200, **extra: Any) -> HttpResponse:
        context = {
            "form": form,
            "v": picked,
            "action": action,
            "back_url": reverse("portal:damaged_list"),
            "reload_url": f"{action}?variant={variant_id}" if variant_id else action,
            "pick_to": "damaged",
            "error_lines": [],
            "stale": False,
            **extra,
        }
        return render(request, template, context, status=status)

    if request.method != "POST":
        initial: dict[str, Any] = {}
        if picked:
            initial.update(
                variant=picked["variant_id"], expected_on_hand=picked["on_hand"], batch=uuid4()
            )
        return reply(MarkDamagedForm(initial=initial))

    form = MarkDamagedForm(request.POST)
    if picked is None:
        return reply(form, 422, error_lines=[_("Choose a product.")])
    if not form.is_valid():
        return reply(form, 422)
    data = form.cleaned_data
    try:
        services.mark_damaged(
            actor=user,
            variant_id=data["variant"],
            qty=data["qty"],
            expected_on_hand=data["expected_on_hand"],
            note=data["note"],
            batch=data.get("batch"),
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except AlreadySavedError:
        messages.info(request, _("Already saved."))
        return redirect("portal:damaged_list")
    except ValidationFailed as exc:
        return reply(form, 422, error_lines=put_service_errors(form, exc.errors))
    except StockError as exc:
        return reply(
            form,
            status_for(exc),
            error_lines=short_lines(exc),
            stale=isinstance(exc, StaleEditError),
        )
    messages.success(request, _("Marked as damaged."))
    return redirect("portal:damaged_list")


# ---- write off, repair -------------------------------------------------------------


@require_role(*OWNER)
@require_http_methods(["GET", "POST"])
def damaged_action(request: HttpRequest, lot_id: int, action: str) -> HttpResponse:
    user = current_user(request)
    spec = ACTIONS.get(action)
    if spec is None:
        raise Http404("Unknown action")
    row = selectors.damaged_list_with_cost().filter(id=lot_id).first()
    lot_url = reverse("portal:damaged_action", kwargs={"lot_id": lot_id, "action": action})
    list_url = reverse("portal:damaged_list")
    modal = in_modal(request)

    def leave() -> HttpResponse:
        return go_to(page_behind(request, list_url)) if modal else redirect(list_url)

    if row is None:  # unknown, or already empty (another action took the last units)
        if (modal or request.method == "POST") and DamagedLot.objects.filter(pk=lot_id).exists():
            messages.error(request, _("The damaged stock changed since you opened this."))
            return leave()
        raise Http404("No such damaged lot")
    lot = dress(row)
    lot["source_label"] = str(SOURCE_LABELS.get(lot["source"], lot["source"]))

    def reply(form: DamagedActionForm, status: int = 200, **extra: Any) -> HttpResponse:
        context = {
            "form": form,
            "lot": lot,
            "unit_cents": int(lot["unit_cost"] * 100),
            "action_key": action,
            "spec": spec,
            "action": lot_url,
            "back_url": list_url,
            "reload_url": lot_url,
            "error_lines": [],
            "stale": False,
            **extra,
        }
        page = "_action_modal.html" if modal else "action.html"
        return render(request, f"portal/damaged/{page}", context, status=status)

    if request.method != "POST":
        initial: dict[str, Any] = {"qty": lot["qty_left"], "expected_qty_left": lot["qty_left"]}
        return reply(DamagedActionForm(initial=initial))

    form = DamagedActionForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    data = form.cleaned_data
    common = {
        "actor": user,
        "qty": data["qty"],
        "expected_qty_left": data["expected_qty_left"],
        "note": data["note"],
    }
    try:
        if action == "write-off":
            services.write_off(lot_id, **common)
        else:
            services.repair(lot_id, **common)
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except DamagedLot.DoesNotExist as exc:
        raise Http404("No such damaged lot") from exc
    except ValidationFailed as exc:
        return reply(form, 422, error_lines=put_service_errors(form, exc.errors))
    except StockError as exc:
        return reply(
            form,
            status_for(exc),
            error_lines=short_lines(exc),
            stale=isinstance(exc, StaleEditError),
        )
    messages.success(request, str(spec["done"]))
    return leave()
