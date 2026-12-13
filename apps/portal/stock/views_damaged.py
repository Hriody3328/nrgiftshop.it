"""Damaged stock (F9). Staff see the list with quantities only: the cost selectors, the "at risk"
total and every action are owner-only (S2, S4). Mark damaged, write off, repair and send to the
supplier are confirm pages with a note and the stale `expected_*` stamp.
"""

from decimal import Decimal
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
from apps.stock.selectors import purchases as purchase_selectors
from apps.stock.services import damaged as services

from .forms import int_or_none
from .forms_adjust import DamagedActionForm, MarkDamagedForm
from .pager import numbered_pager, paginate, query_string
from .present import current_user, dress, is_owner, status_for
from .views_adjust import put_service_errors, short_lines, variant_view

PORTAL_ROLES = (Role.OWNER, Role.STAFF)
OWNER = (Role.OWNER,)
SOURCE_LABELS = {"stock": gettext_lazy("From stock"), "return": gettext_lazy("Customer return")}
ACTIONS = {
    "write-off": {
        "title": gettext_lazy("Write off"),
        "ask": gettext_lazy("Write these units off as a loss?"),
        "done": gettext_lazy("Written off."),
        "danger": True,
    },
    "repair": {
        "title": gettext_lazy("Repair"),
        "ask": gettext_lazy("Put these repaired units back into their original lot?"),
        "done": gettext_lazy("Repaired: the units are back in stock."),
        "danger": False,
    },
    "supplier": {
        "title": gettext_lazy("To supplier"),
        "ask": gettext_lazy("Send these units back to the supplier with a credit?"),
        "done": gettext_lazy("Sent to the supplier."),
        "danger": False,
    },
}


# ---- list ---------------------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_GET
def damaged_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    owner = is_owner(request)
    qs = selectors.damaged_list_with_cost() if owner else selectors.damaged_list()
    page, per_page = paginate(user, qs, "damaged", request.GET.get("page"))
    rows = []
    for raw in page.object_list:
        row = dress(raw)
        row["source_label"] = str(SOURCE_LABELS.get(row["source"], row["source"]))
        rows.append(row)
    list_url = reverse("portal:damaged_list")

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string({}, page=number)}"

    context = {
        "rows": rows,
        "page": page,
        "pager": numbered_pager(page, link, key="damaged", per_page=per_page, next_url=list_url),
        "list_url": list_url,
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


# ---- write off, repair, to supplier -------------------------------------------------------------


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
    if row is None:  # unknown, or already empty (another action took the last units)
        if request.method == "POST" and DamagedLot.objects.filter(pk=lot_id).exists():
            messages.error(request, _("The damaged stock changed since you opened this."))
            return redirect(list_url)
        raise Http404("No such damaged lot")
    lot = dress(row)
    with_supplier = action == "supplier"
    cost_each: Decimal = lot["unit_cost"]

    def reply(form: DamagedActionForm, status: int = 200, **extra: Any) -> HttpResponse:
        context = {
            "form": form,
            "lot": lot,
            "action_key": action,
            "spec": spec,
            "with_supplier": with_supplier,
            "suppliers": list(purchase_selectors.supplier_choices()) if with_supplier else [],
            "supplier_id": int_or_none(str(form["supplier"].value() or ""))
            if with_supplier
            else None,
            "action": lot_url,
            "back_url": list_url,
            "reload_url": lot_url,
            "unit_cost_text": f"{cost_each:.2f}",
            # a hint only: the field stays empty and the service then credits qty x unit cost
            "credit_hint": (int_or_none(str(form["qty"].value() or "")) or lot["qty_left"])
            * cost_each,
            "error_lines": [],
            "stale": False,
            **extra,
        }
        return render(request, "portal/damaged/action.html", context, status=status)

    if request.method != "POST":
        initial: dict[str, Any] = {"qty": lot["qty_left"], "expected_qty_left": lot["qty_left"]}
        return reply(DamagedActionForm(initial=initial, with_supplier=with_supplier))

    form = DamagedActionForm(request.POST, with_supplier=with_supplier)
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
        elif action == "repair":
            services.repair(lot_id, **common)
        else:
            services.damaged_to_supplier(
                lot_id,
                supplier_id=form.supplier_id,
                credit_amount=data.get("credit_amount"),
                **common,
            )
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
    return redirect(list_url)
