"""Suppliers: list, new, edit, owner deactivate / reactivate, and the quick add inside the
purchase form (F2). Thin: forms check shape, `apps.stock` services own the rules."""

from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.portal.orders.views import protect
from apps.stock.errors import (
    NothingChangedError,
    PermissionDeniedError,
    StockError,
    ValidationFailed,
)
from apps.stock.models import Supplier
from apps.stock.selectors import purchases as purchase_selectors
from apps.stock.selectors import supplier_payments as money_selectors
from apps.stock.selectors import suppliers as selectors
from apps.stock.services import suppliers as services

from . import texts
from .forms import QuickSupplierForm, SupplierForm, clean_q, int_or_none
from .pager import numbered_pager, paginate, query_string
from .present import current_user, is_owner

PORTAL_ROLES = (Role.OWNER, Role.STAFF)


def _service_errors(form: Any, exc: ValidationFailed) -> list[str]:
    lines: list[str] = []
    for key, messages_ in exc.errors.items():
        for message in messages_:
            text = texts.translate(message)
            if key in form.fields:
                form.add_error(key, text)
            else:
                lines.append(text)
    return lines


def _banner(exc: StockError) -> list[str]:
    return [texts.translate(r) for r in exc.reasons] or [_("Something went wrong.")]


# ---- list ---------------------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_GET
def supplier_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    owner = is_owner(request)
    q = clean_q(request.GET.get("q"))
    inactive = owner and request.GET.get("inactive") == "1"
    qs = selectors.supplier_list(q=q, include_inactive=inactive)
    page, per_page = paginate(user, qs, "suppliers", request.GET.get("page"))
    list_url = reverse("portal:supplier_list")
    base = {"q": q, "inactive": "1" if inactive else ""}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    context = {
        "rows": list(page.object_list),
        "page": page,
        "pager": numbered_pager(
            page,
            link,
            key="suppliers",
            per_page=per_page,
            next_url=f"{list_url}?{query_string(base)}",
        ),
        "q": q,
        "inactive": inactive,
        "inactive_url": f"{list_url}?{query_string(base, inactive='' if inactive else '1')}",
        "has_filters": bool(q or inactive),
        "is_owner": owner,
        "list_url": list_url,
    }
    return render(request, "portal/suppliers/list.html", context)


# ---- new / edit ---------------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def supplier_new(request: HttpRequest) -> HttpResponse:
    template = "portal/suppliers/form.html"

    def ctx(form: SupplierForm, **extra: Any) -> dict[str, Any]:
        return {
            "form": form,
            "is_new": True,
            "action": reverse("portal:supplier_new"),
            "back_url": reverse("portal:supplier_list"),
            "error_lines": [],
            "stale": False,
            **extra,
        }

    if request.method != "POST":
        return render(request, template, ctx(SupplierForm()))
    form = SupplierForm(request.POST)
    if not form.is_valid():
        return render(request, template, ctx(form), status=422)
    try:
        services.create_supplier(actor=current_user(request), **form.service_kwargs())
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        lines = _service_errors(form, exc)
        return render(request, template, ctx(form, error_lines=lines), status=422)
    messages.success(request, _("Supplier added."))
    return redirect("portal:supplier_list")


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def supplier_edit(request: HttpRequest, supplier_id: int) -> HttpResponse:
    user = current_user(request)
    owner = is_owner(request)
    template = "portal/suppliers/form.html"

    def page_ctx(form: SupplierForm, detail: Any, **extra: Any) -> dict[str, Any]:
        # plan-020: what is owed to the supplier, its credit and its payments are the owner's (D3)
        money: dict[str, Any] = {}
        if owner:
            money = {
                "due": money_selectors.supplier_due_with_cost(supplier_id),
                "credit": money_selectors.supplier_credit_with_cost(supplier_id),
                "history": money_selectors.supplier_history_with_cost(supplier_id),
                "legacy_notes": money_selectors.legacy_credit_notes_with_cost(supplier_id),
            }
        return {
            **money,
            "form": form,
            "is_new": False,
            "s": detail,
            "action": reverse("portal:supplier_edit", kwargs={"supplier_id": supplier_id}),
            "back_url": reverse("portal:supplier_list"),
            "is_owner": owner,
            "error_lines": [],
            "stale": False,
            "now": timezone.now(),
            **extra,
        }

    detail = selectors.supplier_detail(supplier_id, viewer=user)
    if detail is None or (not detail.active and not owner):  # staff never open an inactive one
        raise Http404("No such supplier")
    if request.method != "POST":
        form = SupplierForm(
            edit=True,
            initial={
                "name": detail.name,
                "phone": detail.phone,
                "email": detail.email,
                "vat_no": detail.vat_no,
                "notes": detail.notes,
                "loaded_at": detail.updated_at.isoformat(),
            },
        )
        return protect(render(request, template, page_ctx(form, detail)))
    form = SupplierForm(request.POST, edit=True)
    if not form.is_valid():
        return protect(render(request, template, page_ctx(form, detail), status=422))
    try:
        services.update_supplier(
            supplier_id,
            actor=user,
            loaded_at=form.cleaned_data["loaded_at"],
            **form.service_kwargs(),
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except Supplier.DoesNotExist as exc:
        raise Http404("No such supplier") from exc
    except NothingChangedError:
        messages.info(request, _("Nothing changed."))
        return redirect("portal:supplier_list")
    except ValidationFailed as exc:
        lines = _service_errors(form, exc)
        ctx = page_ctx(form, detail, error_lines=lines)
        return protect(render(request, template, ctx, status=422))
    except StockError as exc:  # stale form: the typed values stay
        ctx = page_ctx(form, detail, error_lines=_banner(exc), stale=True)
        return protect(render(request, template, ctx, status=409))
    messages.success(request, _("Saved."))
    return redirect("portal:supplier_list")


@require_role(Role.OWNER)
@require_POST
def supplier_active(request: HttpRequest, supplier_id: int) -> HttpResponse:
    active = request.POST.get("active") == "1"
    try:
        services.set_supplier_active(supplier_id, active, actor=current_user(request))
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except Supplier.DoesNotExist as exc:
        raise Http404("No such supplier") from exc
    messages.success(request, _("Supplier reactivated.") if active else _("Supplier deactivated."))
    return redirect("portal:supplier_edit", supplier_id=supplier_id)


# ---- quick add inside the purchase form ---------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_POST
def supplier_quick(request: HttpRequest) -> HttpResponse:
    """hx-post from the purchase form's "+ New" sheet: the supplier field comes back with the new
    (or existing) supplier selected; an error re-opens the sheet (422)."""
    selected = int_or_none(request.POST.get("supplier"))
    form = QuickSupplierForm(request.POST)
    status = 200
    error = ""
    if form.is_valid():
        try:
            supplier = services.quick_supplier(
                actor=current_user(request), name=form.cleaned_data["name"]
            )
            selected = supplier.pk
        except PermissionDeniedError as exc:
            raise PermissionDenied from exc
        except ValidationFailed as exc:
            error = texts.translate(next(iter(next(iter(exc.errors.values()), [""])), ""))
            status = 422
    else:
        error = str(next(iter(form.errors.get("name", [""])), ""))
        status = 422
    context = {
        "suppliers": purchase_selectors.supplier_choices_keeping(selected),
        "supplier_id": selected,
        "quick_error": error,
        "quick_name": request.POST.get("name", "") if status == 422 else "",
        "quick_open": status == 422,
        "oob": True,
    }
    return render(request, "portal/purchases/_supplier_field.html", context, status=status)
