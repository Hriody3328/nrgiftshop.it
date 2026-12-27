"""Suppliers: list, new, edit, owner deactivate / reactivate, and the quick add inside the
purchase form (F2). Thin: forms check shape, `apps.stock` services own the rules."""

import json
from decimal import Decimal
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.portal.orders.views import protect
from apps.portal.reports.http import report_link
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


NEW_DIALOG = "portal/suppliers/_new_dialog.html"


def _dialog_form(data: Any = None) -> SupplierForm:
    """The form of the "New supplier" dialog on the list: its own ids (the list may hold other
    fields); the name box takes the focus when the dialog opens and feeds the initials badge."""
    form = SupplierForm(data, auto_id="sn_%s")
    form.fields["name"].widget.attrs.update({"data-dialog-focus": "", "data-sup-name": ""})
    return form


def _in_dialog(request: HttpRequest) -> bool:
    return request.POST.get("in_dialog") == "1" and request.headers.get("HX-Request") == "true"


# ---- list ---------------------------------------------------------------------------------------

# The filter cards above the list: (show value, label, icon, owner only). Each carries its count.
SUPPLIER_CHIPS = (
    ("", _lazy("All"), "users", False),
    ("due", _lazy("Due"), "alert", True),
    ("credit", _lazy("Credit"), "card", True),
    ("month", _lazy("This month"), "clock", False),
    ("inactive", _lazy("Inactive"), "lock", True),
)


def _initials(name: str) -> str:
    words = [w for w in name.replace("-", " ").split() if w[:1].isalnum()]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


@require_role(*PORTAL_ROLES)
@require_GET
def supplier_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    owner = is_owner(request)
    q = clean_q(request.GET.get("q"))
    show = request.GET.get("show", "")
    if request.GET.get("inactive") == "1":  # older links
        show = "inactive"
    allowed = {
        value for value, _label, _icon, owner_only in SUPPLIER_CHIPS if owner or not owner_only
    }
    if show not in allowed:
        show = ""
    day = timezone.localdate()

    # one row per supplier (tens): the cards are counted here; the money only for the owner (D3)
    flags = selectors.supplier_flags(q=q, today=day)
    live = [f for f in flags if f.active and f.match]
    counts = {
        "": len(live),
        "month": sum(1 for f in live if f.month),
        "inactive": sum(1 for f in flags if not f.active and f.match),
    }
    balances: dict[int, tuple[Any, Any]] = {}
    owed = None
    due_amount = credit_amount = None
    ids: set[int] | None = None
    if owner:
        balances = money_selectors.supplier_balances_with_cost()
        zero = Decimal("0.00")
        owed = sum((balances[f.id][0] for f in flags if f.active and f.id in balances), zero)
        due_ids = {f.id for f in live if balances[f.id][0] > 0}
        credit_ids = {f.id for f in live if balances[f.id][1] > 0}
        counts["due"], counts["credit"] = len(due_ids), len(credit_ids)
        due_amount = sum((balances[i][0] for i in due_ids), zero)
        credit_amount = sum((balances[i][1] for i in credit_ids), zero)
        if show == "due":
            ids = due_ids
        elif show == "credit":
            ids = credit_ids
    if show == "month":
        ids = {f.id for f in live if f.month}
    qs = selectors.supplier_list(q=q, inactive_only=show == "inactive", ids=ids, today=day)
    page, per_page = paginate(user, qs, "suppliers", request.GET.get("page"))
    list_url = reverse("portal:supplier_list")
    base = {"q": q, "show": show}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    rows = []
    for r in page.object_list:
        due, credit = balances.get(r["id"], (None, None))
        rows.append(
            {
                **r,
                "initials": _initials(r["name"]),
                "tone": r["id"] % 5,
                "due": due,
                "credit": credit if credit is not None and credit > 0 else None,
                "is_due": bool(due and due > 0),
            }
        )
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": counts.get(value, 0),
            "url": f"{list_url}?{query_string(base, show=value)}" if (q or value) else list_url,
            "on": show == value,
            "amount": {"due": due_amount, "credit": credit_amount}.get(value) or None,
        }
        for value, label, icon, owner_only in SUPPLIER_CHIPS
        if owner or not owner_only
    ]
    context = {
        "rows": rows,
        "page": page,
        "pager": numbered_pager(
            page,
            link,
            key="suppliers",
            per_page=per_page,
            next_url=f"{list_url}?{query_string(base)}",
        ),
        "q": q,
        "show": show,
        "chips": chips,
        "owed": owed,
        "has_filters": bool(q or show),
        "is_owner": owner,
        "list_url": list_url,
        "new_form": _dialog_form(),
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
    # from the dialog on the list: an error comes back as the open dialog (swapped in place), a save
    # moves to the list without a reload (HX-Location) and shows the toast there
    in_dialog = _in_dialog(request)
    form = _dialog_form(request.POST) if in_dialog else SupplierForm(request.POST)

    def refused(lines: list[str]) -> HttpResponse:
        if in_dialog:
            for name in form.errors:  # htmx focuses the first box to fix once the dialog is back
                if name in form.fields:
                    form.fields[name].widget.attrs["autofocus"] = ""
                    break
            dialog = {"new_form": form, "dialog_open": True, "error_lines": lines}
            return render(request, NEW_DIALOG, dialog, status=422)
        return render(request, template, ctx(form, error_lines=lines), status=422)

    if not form.is_valid():
        return refused([])
    try:
        services.create_supplier(actor=current_user(request), **form.service_kwargs())
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        return refused(_service_errors(form, exc))
    messages.success(request, _("Supplier added."))
    if in_dialog:
        reply = HttpResponse(status=204)
        to_list = {"path": reverse("portal:supplier_list"), "target": "body"}
        reply["HX-Location"] = json.dumps(to_list)
        return reply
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
                # the Ledger button opens the ledger in the report modal (its href: the viewer page)
                "ledger_report": report_link(
                    kind=_("Ledger"),
                    ref=detail.name,
                    name="supplier_ledger",
                    kwargs={"supplier_id": supplier_id},
                ),
            }
        return {
            **money,
            "form": form,
            "is_new": False,
            "s": detail,
            "action": reverse("portal:supplier_edit", kwargs={"supplier_id": supplier_id}),
            "back_url": reverse("portal:supplier_list"),
            "is_owner": owner,
            # view mode with an Edit button; a form sent back with errors is shown open
            "editing": form.is_bound,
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
        return redirect("portal:supplier_edit", supplier_id=supplier_id)
    except ValidationFailed as exc:
        lines = _service_errors(form, exc)
        ctx = page_ctx(form, detail, error_lines=lines)
        return protect(render(request, template, ctx, status=422))
    except StockError as exc:  # stale form: the typed values stay
        ctx = page_ctx(form, detail, error_lines=_banner(exc), stale=True)
        return protect(render(request, template, ctx, status=409))
    messages.success(request, _("Saved."))
    # back to the supplier page, in view mode, with the toast (owner 2026-12-22)
    return redirect("portal:supplier_edit", supplier_id=supplier_id)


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
        "supplier": purchase_selectors.supplier_option(selected, keep=selected),
        "supplier_id": selected,
        "supplier_keep": selected,
        "quick_error": error,
        "quick_name": request.POST.get("name", "") if status == 422 else "",
        "quick_open": status == 422,
        "oob": True,
    }
    return render(request, "portal/purchases/_supplier_field.html", context, status=status)
