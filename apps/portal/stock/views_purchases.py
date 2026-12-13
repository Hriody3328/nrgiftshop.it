"""Purchases: list, new, find sheet, line fragment, detail, edit, void (F3, F4).

Thin: forms check shape, `apps.stock` services own the rules, the locks and the audit rows.
Money is read through `*_with_cost` selectors, and only for a viewer who passed
`rules.can_see_purchase_costs` (owner, or the author inside the 24 h window): S2, D3."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.shop.selectors import get_settings
from apps.stock import rules
from apps.stock.errors import (
    DuplicateEntryError,
    NothingChangedError,
    PermissionDeniedError,
    StaleEditError,
    StockError,
    ValidationFailed,
)
from apps.stock.selectors import purchases as selectors
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchases import LineInput, receive_purchase, void_purchase

from . import rates, texts
from .forms import (
    LineRow,
    PurchaseHeaderForm,
    VoidForm,
    apply_service_errors,
    clean_q,
    int_or_none,
    read_lines,
    today,
)
from .pager import numbered_pager, paginate, query_string
from .present import current_user, dress, is_owner

PORTAL_ROLES = (Role.OWNER, Role.STAFF)
_BLANK_VARIANT = {"name": "", "label": "", "sku": "", "thumb_url": ""}
_INCOMPLETE = "The form is incomplete. Reload the page and try again."


# ---- helpers ------------------------------------------------------------------------------------


def _status_for(exc: StockError) -> int:
    if isinstance(exc, PermissionDeniedError):
        return 403
    if isinstance(exc, ValidationFailed):
        return 422
    return 409


def _banner(exc: StockError) -> list[str]:
    return [texts.translate(r) for r in exc.reasons] or [_("Something went wrong.")]


def _header_or_404(purchase_id: int) -> dict[str, Any]:
    header = selectors.purchase_detail(purchase_id)
    if header is None:
        raise Http404("No such purchase")
    return header


def _may_edit(header: dict[str, Any], user: Any) -> bool:
    return rules.edit_window_open(
        header["created_by_id"], header["created_at"], user, timezone.now()
    )


def _may_see_costs(header: dict[str, Any], user: Any) -> bool:
    return rules.can_see_purchase_costs(
        header["created_by_id"], header["created_at"], user, timezone.now()
    )


def _closed(request: HttpRequest, header: dict[str, Any]) -> HttpResponse:
    """403 page for a staff member whose edit window is over (or who is not the author)."""
    user = current_user(request)
    own = header["created_by_id"] == user.pk
    message = (
        _("The 24-hour edit window has closed.")
        if own
        else _("You can only change your own purchases.")
    )
    context = {"message": message, "back_url": _detail_url(header["id"])}
    return render(request, "portal/purchases/locked.html", context, status=403)


def _detail_url(purchase_id: int) -> str:
    return reverse("portal:purchase_detail", kwargs={"purchase_id": purchase_id})


def _supplier_choices(keep: int | None = None, keep_name: str = "") -> list[dict[str, Any]]:
    choices = list(selectors.supplier_choices())
    if keep and all(c["id"] != keep for c in choices):
        choices.append({"id": keep, "name": keep_name})  # an inactive supplier stays selectable
    return choices


def _line_views(
    rows: list[LineRow],
    variants: dict[int, dict[str, Any]],
    used: dict[int, int] | None = None,
    used_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        info = {**_BLANK_VARIANT, **variants.get(row.variant_id or 0, {})}
        used_qty = (used or {}).get(row.line_id or 0, 0)
        out.append(
            {
                **info,
                "variant_id": row.variant_id,
                "line_id": row.line_id,
                "qty": row.qty,
                "unit_cost": row.unit_cost,
                "remove": row.remove,
                "errors": row.errors,
                "used_qty": used_qty,
                "locked": row.line_id in (used_ids or set()),
            }
        )
    return out


def _variant_map(ids: list[int | None]) -> dict[int, dict[str, Any]]:
    wanted = [i for i in ids if i]
    if not wanted:
        return {}
    return {v["variant_id"]: dress(v) for v in selectors.variants_by_ids(wanted)}


def _find_groups(rows: Any) -> list[dict[str, Any]]:
    """Consecutive rows of one product become one group (a button, or chips for variants)."""
    groups: list[dict[str, Any]] = []
    for raw in rows:
        row = dress(raw)
        if not groups or groups[-1]["product_id"] != row["product_id"]:
            groups.append(
                {
                    "product_id": row["product_id"],
                    "name": row["name"],
                    "thumb_url": row["thumb_url"],
                    "offline": not row["product_active"],
                    "single": row["variants_in_product"] <= 1,
                    "items": [],
                }
            )
        groups[-1]["items"].append(row)
    return groups


def _fields_errors(form: Any, errors: dict[str, list[str]]) -> list[str]:
    """Service errors next to their fields; the rest become banner lines."""
    lines: list[str] = []
    for key, messages_ in errors.items():
        for message in messages_:
            if key in form.fields:
                form.add_error(key, message)
            else:
                lines.append(message)
    return lines


# ---- list ---------------------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_GET
def purchase_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    q = clean_q(request.GET.get("q"))
    supplier_id = int_or_none(request.GET.get("supplier"))
    mine = request.GET.get("mine") == "1"
    qs = selectors.purchase_list(q=q, supplier_id=supplier_id, author_id=user.pk if mine else None)
    page, per_page = paginate(user, qs, "purchases", request.GET.get("page"))
    now = timezone.now()
    rows = list(page.object_list)
    seen = {
        r["id"]
        for r in rows
        if rules.can_see_purchase_costs(r["created_by_id"], r["created_at"], user, now)
    }
    totals = selectors.totals_with_cost(seen) if seen else {}
    rows = [{**r, "total": totals.get(r["id"]), "show_total": r["id"] in seen} for r in rows]
    list_url = reverse("portal:purchase_list")
    base = {"q": q, "supplier": supplier_id, "mine": "1" if mine else ""}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    context = {
        "rows": rows,
        "page": page,
        "pager": numbered_pager(
            page,
            link,
            key="purchases",
            per_page=per_page,
            next_url=f"{list_url}?{query_string(base)}",
        ),
        "q": q,
        "supplier_id": supplier_id,
        "mine": mine,
        "mine_url": f"{list_url}?{query_string(base, mine='' if mine else '1')}",
        "suppliers": list(selectors.supplier_choices()),
        "has_filters": bool(q or supplier_id or mine),
        "list_url": list_url,
    }
    return render(request, "portal/purchases/list.html", context)


# ---- new ----------------------------------------------------------------------------------------


def _form_context(
    request: HttpRequest,
    form: PurchaseHeaderForm,
    lines: list[dict[str, Any]],
    **extra: Any,
) -> dict[str, Any]:
    user = current_user(request)
    chosen = form["supplier"].value()
    supplier_id = int_or_none(str(chosen)) if chosen not in (None, "") else None
    return {
        "form": form,
        "lines": lines,
        "suppliers": _supplier_choices(
            extra.pop("keep_supplier", None), extra.pop("keep_name", "")
        ),
        "supplier_id": supplier_id,
        "include_vat": get_settings().purchase_rates_include_vat,
        "is_owner": is_owner(request),
        "recent_groups": _find_groups(selectors.recent_variants(user, 8)),
        "error_lines": [],
        "stale": False,
        "edit_until": None,
        "quick_open": False,
        "quick_name": "",
        "quick_error": "",
        **extra,
    }


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def purchase_new(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    template = "portal/purchases/form.html"
    action = reverse("portal:purchase_new")
    base = {
        "action": action,
        "reload_url": action,
        "back_url": reverse("portal:purchase_list"),
        "edit": False,
    }
    if request.method != "POST":
        wanted = int_or_none(request.GET.get("supplier"))
        choices = {c["id"] for c in selectors.supplier_choices()}
        last = selectors.last_supplier_for(user)
        supplier = wanted if wanted in choices else (last["id"] if last else None)
        form = PurchaseHeaderForm(
            initial={
                "entry_key": uuid4(),
                "date": today(),
                "supplier": supplier or "",
                "rates_include_vat": "1" if get_settings().purchase_rates_include_vat else "0",
            }
        )
        return render(request, template, _form_context(request, form, [], **base))

    form = PurchaseHeaderForm(request.POST)
    rows, complete = read_lines(request.POST, edit=False)
    valid = form.is_valid()
    variants = _variant_map([r.variant_id for r in rows])

    def reply(status: int, **extra: Any) -> HttpResponse:
        ctx = _form_context(request, form, _line_views(rows, variants), **base, **extra)
        return render(request, template, ctx, status=status)

    if not complete:
        return reply(422, error_lines=[_(_INCOMPLETE)])
    if not valid or any(r.errors for r in rows):
        return reply(422)
    data = form.cleaned_data
    try:
        purchase, created = receive_purchase(
            actor=user,
            entry_key=data["entry_key"],
            supplier_id=data["supplier"],
            date=data["date"],
            invoice_ref=data["invoice_ref"],
            note=data["note"],
            lines=[LineInput(r.variant_id, r.qty_value, r.cost_value) for r in rows],  # type: ignore[arg-type]
            expected_rates_include_vat=data["rates_include_vat"] == "1",
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        rest = apply_service_errors(rows, exc.errors)
        banner = _fields_errors(form, rest)
        return reply(422, error_lines=banner)
    except DuplicateEntryError as exc:
        form.data = form.data.copy()
        form.data["entry_key"] = str(uuid4())  # type: ignore[index]
        return reply(409, error_lines=_banner(exc))
    except StockError as exc:
        return reply(
            _status_for(exc), error_lines=_banner(exc), stale=isinstance(exc, StaleEditError)
        )
    if created:
        count = len(rows)
        pcs = sum(r.qty_value or 0 for r in rows)
        _note_rate_jumps(request, purchase.pk, purchase.date)
        messages.success(
            request,
            ngettext(
                "Saved: %(n)d line, %(q)d pcs",
                "Saved: %(n)d lines, %(q)d pcs",
                count,
            )
            % {"n": count, "q": pcs},
        )
    else:
        messages.info(request, _("Already saved."))
    return redirect(_detail_url(purchase.pk))


def _note_rate_jumps(request: HttpRequest, purchase_id: int, purchase_date: Any) -> None:
    """Owner only (S2): a note after saving when a new lot costs 10 % or more above the last one.
    It carries a count, never an amount."""
    if not is_owner(request):
        return
    jumps = rates.purchase_jumps(purchase_id, purchase_date)
    if jumps:
        messages.warning(
            request,
            ngettext(
                "Rate up on %(n)d product: check its selling price on the stock page.",
                "Rate up on %(n)d products: check their selling prices on the stock page.",
                len(jumps),
            )
            % {"n": len(jumps)},
        )


# ---- find sheet and line fragments --------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_GET
def purchase_find(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    q = clean_q(request.GET.get("q"), 60)
    if not q:
        mode, rows = "recent", selectors.recent_variants(user, 8)
    elif len(q) < 2:
        mode, rows = "short", []
    else:
        found = list(selectors.find_variants(q, 20))
        mode, rows = ("results" if found else "none"), found
    context = {
        "mode": mode,
        "groups": _find_groups(rows),
        "edit": request.GET.get("edit") == "1",
        "q": q,
    }
    return render(request, "portal/purchases/_find.html", context)


@require_role(*PORTAL_ROLES)
@require_GET
def purchase_line(request: HttpRequest) -> HttpResponse:
    variant_id = int_or_none(request.GET.get("variant"))
    variants = _variant_map([variant_id])
    info = variants.get(variant_id or 0)
    if info is None:
        raise Http404("No such variant")
    owner = is_owner(request)
    hint = selectors.last_unit_cost(variant_id) if owner and variant_id else None
    line = {
        **info,
        "line_id": None,
        "qty": "1",
        "unit_cost": "",
        "remove": False,
        "errors": {},
        "used_qty": 0,
        "locked": False,
    }
    context = {
        "line": line,
        "edit": request.GET.get("edit") == "1",
        "is_owner": owner,
        "hint": hint,
    }
    return render(request, "portal/purchases/_line.html", context)


# ---- detail -------------------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_GET
def purchase_detail(request: HttpRequest, purchase_id: int) -> HttpResponse:
    user = current_user(request)
    header = _header_or_404(purchase_id)
    show_money = _may_see_costs(header, user)
    owner = is_owner(request)
    lines_qs = (selectors.lines_with_cost if show_money else selectors.lines_public)(purchase_id)
    voided = header["voided_at"] is not None
    # a voided purchase shows the lines its void took out, not those an earlier edit removed
    jumps = rates.purchase_jumps(purchase_id, header["date"]) if owner and show_money else {}
    lines = [
        {**dress(ln), "rate_jump": jumps.get(ln["variant_id"])}
        for ln in lines_qs
        if ln["voided_at"] is None or (voided and ln["voided_at"] == header["voided_at"])
    ]
    total = selectors.totals_with_cost([purchase_id])[purchase_id] if show_money else None
    can_change = not voided and _may_edit(header, user)
    history = []
    if owner:
        history = [
            {
                "at": h["at"],
                "who": h["actor_name"],
                "lines": texts.history_lines(h["action"], h["data"]),
            }
            for h in selectors.history(purchase_id)
        ]
    edit_until = None
    if can_change and not owner:
        edit_until = timezone.localtime(
            header["created_at"] + timedelta(hours=int(settings.STOCK_PURCHASE_EDIT_HOURS))
        )
    context = {
        "p": header,
        "lines": lines,
        "show_money": show_money,
        "total": total,
        "can_change": can_change,
        "edit_until": edit_until,
        "history": history,
        "is_owner": owner,
        "pcs": sum(ln["qty"] for ln in lines),
    }
    return render(request, "portal/purchases/detail.html", context)


# ---- edit ---------------------------------------------------------------------------------------


def _edit_context(
    request: HttpRequest,
    header: dict[str, Any],
    form: PurchaseHeaderForm,
    lines: list[dict[str, Any]],
    **extra: Any,
) -> dict[str, Any]:
    pid = header["id"]
    ctx = _form_context(
        request,
        form,
        lines,
        keep_supplier=header["supplier_id"],
        keep_name=header["supplier_name"] or "",
        **extra,
    )
    owner = is_owner(request)
    edit_until = None
    if not owner and header["voided_at"] is None:
        edit_until = timezone.localtime(
            header["created_at"] + timedelta(hours=int(settings.STOCK_PURCHASE_EDIT_HOURS))
        )
    date_locked = any(ln["locked"] for ln in lines)
    if date_locked:
        form.fields["date"].widget.attrs["readonly"] = "readonly"
    ctx.update(
        {
            "edit": True,
            "edit_until": edit_until,
            "p": header,
            "action": reverse("portal:purchase_edit", kwargs={"purchase_id": pid}),
            "back_url": _detail_url(pid),
            "reload_url": reverse("portal:purchase_edit", kwargs={"purchase_id": pid}),
            "date_locked": date_locked,
            "include_vat": header["rates_include_vat"],
        }
    )
    return ctx


def _used_info(purchase_id: int) -> tuple[dict[int, int], set[int]]:
    used = {
        ln["id"]: ln["used_qty"]
        for ln in selectors.lines_public(purchase_id)
        if ln["voided_at"] is None
    }
    return used, selectors.used_line_ids(purchase_id)


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def purchase_edit(request: HttpRequest, purchase_id: int) -> HttpResponse:
    user = current_user(request)
    header = _header_or_404(purchase_id)
    template = "portal/purchases/form.html"
    used, used_ids = _used_info(purchase_id)

    if request.method != "POST":
        if header["voided_at"] is not None:
            messages.error(request, _("This purchase was voided."))
            return redirect(_detail_url(purchase_id))
        if not _may_edit(header, user):
            return _closed(request, header)
        rows = [
            LineRow(
                line_id=ln["id"],
                variant_id=ln["variant_id"],
                qty=str(ln["qty"]),
                unit_cost=f"{ln['unit_cost']:.2f}",
            )
            for ln in selectors.lines_with_cost(purchase_id)
            if ln["voided_at"] is None
        ]
        form = PurchaseHeaderForm(
            edit=True,
            initial={
                "loaded_at": header["updated_at"].isoformat(),
                "date": header["date"],
                "supplier": header["supplier_id"] or "",
                "invoice_ref": header["invoice_ref"],
                "note": header["note"],
            },
        )
        variants = _variant_map([r.variant_id for r in rows])
        ctx = _edit_context(request, header, form, _line_views(rows, variants, used, used_ids))
        return render(request, template, ctx)

    form = PurchaseHeaderForm(request.POST, edit=True)
    rows, complete = read_lines(request.POST, edit=True)
    valid = form.is_valid()
    variants = _variant_map([r.variant_id for r in rows])

    def reply(status: int, **extra: Any) -> HttpResponse:
        lines = _line_views(rows, variants, used, used_ids)
        return render(
            request, template, _edit_context(request, header, form, lines, **extra), status=status
        )

    if not complete:
        return reply(422, error_lines=[_(_INCOMPLETE)])
    if not valid or any(r.errors for r in rows):
        return reply(422)
    data = form.cleaned_data
    try:
        update_purchase(
            purchase_id,
            actor=user,
            loaded_at=data["loaded_at"],
            supplier_id=data["supplier"],
            date=data["date"],
            invoice_ref=data["invoice_ref"],
            note=data["note"],
            lines=[
                LineEdit(r.line_id, r.variant_id, r.qty_value, r.cost_value, r.remove)  # type: ignore[arg-type]
                for r in rows
            ],
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except NothingChangedError:
        messages.info(request, _("Nothing changed."))
        return redirect(_detail_url(purchase_id))
    except ValidationFailed as exc:
        rest = apply_service_errors(rows, exc.errors)
        return reply(422, error_lines=_fields_errors(form, rest))
    except StockError as exc:
        return reply(
            _status_for(exc), error_lines=_banner(exc), stale=isinstance(exc, StaleEditError)
        )
    messages.success(request, _("Saved."))
    return redirect(_detail_url(purchase_id))


# ---- void ---------------------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def purchase_void(request: HttpRequest, purchase_id: int) -> HttpResponse:
    user = current_user(request)
    header = _header_or_404(purchase_id)
    template = "portal/purchases/void.html"
    lines = [dress(ln) for ln in selectors.lines_public(purchase_id) if ln["voided_at"] is None]

    def reply(form: VoidForm, status: int = 200, **extra: Any) -> HttpResponse:
        ctx = {
            "p": header,
            "form": form,
            "lines": lines,
            "action": reverse("portal:purchase_void", kwargs={"purchase_id": purchase_id}),
            "back_url": _detail_url(purchase_id),
            "error_lines": [],
            **extra,
        }
        return render(request, template, ctx, status=status)

    if request.method != "POST":
        if header["voided_at"] is not None:
            messages.error(request, _("This purchase was voided."))
            return redirect(_detail_url(purchase_id))
        if not _may_edit(header, user):
            return _closed(request, header)
        return reply(VoidForm(initial={"loaded_at": header["updated_at"].isoformat()}))

    form = VoidForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    try:
        void_purchase(
            purchase_id,
            actor=user,
            loaded_at=form.cleaned_data["loaded_at"],
            reason=form.cleaned_data["reason"],
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        translated = {k: [texts.translate(m) for m in v] for k, v in exc.errors.items()}
        return reply(form, 422, error_lines=_fields_errors(form, translated))
    except StockError as exc:
        return reply(form, _status_for(exc), error_lines=_banner(exc))
    messages.success(request, _("Purchase voided."))
    return redirect(_detail_url(purchase_id))
