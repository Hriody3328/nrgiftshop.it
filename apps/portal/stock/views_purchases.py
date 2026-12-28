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
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.utils.translation import ngettext, pgettext_lazy
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core.templatetags.shop_format import money
from apps.portal.orders.views import protect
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
from apps.stock.models import DUE_STATES, SupplierPayMethod
from apps.stock.selectors import purchases as selectors
from apps.stock.selectors import supplier_payments as credit_selectors
from apps.stock.services.pricing import SalePrice, apply_sale_prices, check_sale_prices
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchases import (
    LineInput,
    confirm_purchase,
    receive_purchase,
    void_purchase,
)

from . import rates, texts
from .forms import (
    ConfirmForm,
    LineRow,
    PurchaseHeaderForm,
    VoidForm,
    apply_service_errors,
    clean_q,
    int_or_none,
    read_lines,
    today,
)
from .pager import numbered_pager, option_page, paginate, query_string
from .present import current_user, dress, history_names, is_owner

PORTAL_ROLES = (Role.OWNER, Role.STAFF)
# The filter cards above the list: (show value, label, icon). Each card carries its row count.
PURCHASE_CHIPS = (
    ("", _lazy("All"), "layers"),
    ("mine", _lazy("Mine"), "pencil"),
    ("month", _lazy("This month"), "clock"),
    ("due", _lazy("Due"), "alert"),
    ("voided", pgettext_lazy("purchases filter", "Voided"), "undo"),
)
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


def _pay_url(header: dict[str, Any], owner: bool) -> str:
    """Add payment: the owner pays through Pay supplier with this purchase ticked (when it has a
    supplier and is listed there); staff, purchases with no supplier and untracked ones (Pay
    supplier lists only purchases with something due) keep the single-purchase form."""
    if owner and header["supplier_id"] is not None and header["pay_state"] != "untracked":
        url = reverse("portal:supplier_pay", kwargs={"supplier_id": header["supplier_id"]})
        return f"{url}?purchase={header['id']}"
    return reverse("portal:purchase_pay", kwargs={"purchase_id": header["id"]})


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


def _chosen_supplier(
    supplier_id: int | None, keep: int | None = None, keep_name: str = ""
) -> dict[str, Any] | None:
    """The supplier combo's one server-drawn option (the rest load from purchase_supplier_options):
    the chosen supplier when it may be chosen. An edit's own supplier (`keep`) stays, even when it
    is inactive now."""
    if supplier_id and supplier_id == keep:
        return {"id": keep, "name": keep_name}
    return selectors.supplier_option(supplier_id)


def _credit_for(supplier_id: int | None) -> Any:
    """Owner only: the supplier's credit when there is some (shown as "will be used")."""
    if supplier_id is None:
        return None
    return credit_selectors.supplier_credit_with_cost(supplier_id) or None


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
                "sale": row.sale,
                "sale_was": row.sale_was,
                "errors": row.errors,
                "used_qty": used_qty,
                "locked": row.line_id in (used_ids or set()),
            }
        )
    return out


def _money_text(value: Any) -> str:
    return "" if value is None else f"{value:.2f}"


# ---- selling prices typed on the form (owner only, M5) ------------------------------------------


def _sale_items(rows: list[LineRow]) -> list[SalePrice]:
    """The selling prices the owner changed on the form (one per variant)."""
    items: dict[int, SalePrice] = {}
    for row in rows:
        if row.sale_changed and row.variant_id not in items:
            items[row.variant_id] = SalePrice(  # type: ignore[index]
                row.variant_id,  # type: ignore[arg-type]
                row.sale_value,  # type: ignore[arg-type]
                row.sale_was_value,
            )
    return list(items.values())


def _sale_errors_on_rows(rows: list[LineRow], items: list[SalePrice], user: Any) -> bool:
    """Before saving: a price the catalogue would refuse goes on its line. True if any."""
    if not items:
        return False
    errors = check_sale_prices(items, actor=user)
    for row in rows:
        if row.sale_changed and row.variant_id in errors:
            for message in errors[row.variant_id]:  # type: ignore[index]
                row.add_error("sale", texts.translate(message))
    return bool(errors)


def _variant_name(variants: dict[int, dict[str, Any]], variant_id: int) -> str:
    info = variants.get(variant_id) or {}
    name = info.get("name") or str(variant_id)
    return f"{name} {info['label']}" if info.get("label") else name


def _apply_sales(
    request: HttpRequest,
    user: Any,
    items: list[SalePrice],
    variants: dict[int, dict[str, Any]],
    *,
    purchase_id: int,
    purchase_number: str,
) -> tuple[set[int], bool]:
    """After the purchase is saved: set the selling prices and say what happened. Returns the
    variant ids now at the price the form asked for, and whether a message was added."""
    if not items:
        return set(), False
    try:
        result = apply_sale_prices(
            items, actor=user, purchase_id=purchase_id, purchase_number=purchase_number
        )
    except StockError:
        messages.warning(request, _("The selling prices were not updated."))
        return set(), True
    if result.changed:
        messages.success(
            request,
            ngettext(
                "Selling price updated: %(n)d product.",
                "Selling prices updated: %(n)d products.",
                len(result.changed),
            )
            % {"n": len(result.changed)},
        )
    if result.stale:
        names = ", ".join(_variant_name(variants, v) for v in result.stale)
        messages.warning(
            request,
            _("Selling price changed by someone else meanwhile, not updated: %(names)s")
            % {"names": names},
        )
    for variant_id, reasons in result.refused.items():
        why = " ".join(texts.translate(r) for r in reasons)
        messages.warning(
            request,
            _("Selling price not updated for %(name)s: %(why)s")
            % {"name": _variant_name(variants, variant_id), "why": why},
        )
    return result.priced, bool(result.changed or result.stale or result.refused)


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


def _with_query(url: str, query: str) -> str:
    return f"{url}?{query}" if query else url


@require_role(*PORTAL_ROLES)
@require_GET
def purchase_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    owner = is_owner(request)
    q = clean_q(request.GET.get("q"))
    supplier_id = int_or_none(request.GET.get("supplier"))
    show = request.GET.get("show", "")
    if request.GET.get("mine") == "1":  # older links
        show = "mine"
    if show not in selectors.PURCHASE_SHOWS:
        show = ""
    day = timezone.localdate()
    qs = selectors.purchase_list(
        q=q, supplier_id=supplier_id, show=show, author_id=user.pk if show else None, today=day
    )
    page, per_page = paginate(user, qs, "purchases", request.GET.get("page"))
    now = timezone.now()
    rows = list(page.object_list)
    seen = {
        r["id"]
        for r in rows
        if rules.can_see_purchase_costs(r["created_by_id"], r["created_at"], user, now)
    }
    # plan-018: the amount to pay, paid and due of the rows the viewer may see money for (D3)
    pays = selectors.pay_summary_with_cost(seen)
    rows = [
        {
            **r,
            "pay": pays.get(r["id"]),
            "show_total": r["id"] in seen,
            # the colour every viewer sees: something to pay (a state, not an amount)
            "due_mark": r["voided_at"] is None and r["pay_state"] in DUE_STATES,
        }
        for r in rows
    ]
    list_url = reverse("portal:purchase_list")
    base = {"q": q, "supplier": supplier_id, "show": show}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    counts = selectors.purchase_show_counts(
        q=q, supplier_id=supplier_id, author_id=user.pk, today=day
    )
    due_sum = selectors.due_sum_with_cost(q=q, supplier_id=supplier_id) if owner else None
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": counts.get(value or "all", 0),
            "url": _with_query(list_url, query_string(base, show=value)),
            "on": show == value,
            # owner only (S2): what the purchases on this card still owe
            "amount": due_sum if value == "due" and due_sum else None,
        }
        for value, label, icon in PURCHASE_CHIPS
    ]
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
        "show": show,
        "chips": chips,
        "is_owner": owner,
        # owner only (S2): what this month's purchases cost
        "month": selectors.month_spend_with_cost(day) if owner else None,
        "suppliers": list(selectors.supplier_choices()),
        "has_filters": bool(q or supplier_id or show),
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
    edit = bool(extra.get("edit"))
    chosen = form["supplier"].value()
    supplier_id = int_or_none(str(chosen)) if chosen not in (None, "") else None
    keep = extra.pop("keep_supplier", None)
    owner = is_owner(request)
    return {
        "form": form,
        "lines": lines,
        "credit": _credit_for(supplier_id) if owner and not edit else None,
        "supplier": _chosen_supplier(supplier_id, keep, extra.pop("keep_name", "")),
        "supplier_id": supplier_id,
        "supplier_keep": keep,
        "include_vat": get_settings().purchase_rates_include_vat,
        "is_owner": owner,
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
        wanted = selectors.supplier_option(int_or_none(request.GET.get("supplier")))
        last = selectors.last_supplier_for(user)
        supplier = wanted["id"] if wanted else (last["id"] if last else None)
        form = PurchaseHeaderForm(
            initial={
                "entry_key": uuid4(),
                "date": today(),
                "supplier": supplier or "",
                "rates_include_vat": "1" if get_settings().purchase_rates_include_vat else "0",
            }
        )
        return protect(render(request, template, _form_context(request, form, [], **base)))

    owner = is_owner(request)
    form = PurchaseHeaderForm(request.POST)
    rows, complete = read_lines(request.POST, edit=False, with_sale=owner)
    valid = form.is_valid()
    variants = _variant_map([r.variant_id for r in rows])

    def reply(status: int, **extra: Any) -> HttpResponse:
        ctx = _form_context(request, form, _line_views(rows, variants), **base, **extra)
        return protect(render(request, template, ctx, status=status))

    if not complete:
        return reply(422, error_lines=[_(_INCOMPLETE)])
    if not valid or any(r.errors for r in rows):
        return reply(422)
    sales = _sale_items(rows) if owner else []
    if _sale_errors_on_rows(rows, sales, user):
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
            bill_total=data["bill_total"],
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
        messages.success(
            request,
            ngettext(
                "Saved: %(n)d line, %(q)d pcs",
                "Saved: %(n)d lines, %(q)d pcs",
                count,
            )
            % {"n": count, "q": pcs},
        )
        _note_credit_used(request, purchase)
        priced, _said = _apply_sales(
            request,
            user,
            sales,
            variants,
            purchase_id=purchase.pk,
            purchase_number=purchase.number,
        )
        _note_rate_jumps(request, purchase.pk, purchase.date, priced)
    else:
        # a replayed post (double tap, or Back + Save): the first post set its prices; this one
        # may carry other values the saved purchase never had, so it sets none
        messages.info(request, _("Already saved."))
        _note_credit_used(request, purchase)  # the same words, read from the stored allocations
    return redirect(_detail_url(purchase.pk))


def _note_credit_used(request: HttpRequest, purchase: Any) -> None:
    """plan-020: when the supplier's credit was put on the new purchase, say so. Read from the
    purchase's STORED allocations (never recomputed), so a replay shows the first message. The
    owner sees "Credit used"; the staff author "paid from supplier credit" (D3): neither says what
    credit the supplier has left, and only a viewer who may see the purchase's money gets it."""
    user = current_user(request)
    if not rules.can_see_purchase_costs(
        purchase.created_by_id, purchase.created_at, user, timezone.now()
    ):
        return
    used, due = credit_selectors.credit_used_with_cost(purchase.pk)
    if used <= 0:
        return
    text = (
        _("Credit %(used)s used, %(due)s still due")
        if is_owner(request)
        else _("%(used)s paid from supplier credit, %(due)s still due")
    )
    messages.info(request, text % {"used": money(used), "due": money(due)})


@require_role(*PORTAL_ROLES)
@require_GET
def purchase_supplier_options(request: HttpRequest) -> HttpResponse:
    """The purchase form's supplier dropdown loads its options from here, 20 at a time
    (static/portal/combo.js, `data-combo-src`): active suppliers whose name holds `q`, plus `keep`
    (an edit's own supplier, inactive now). `?q=&page=&keep=` -> {results: [{id, name}], page,
    pages, total}. Names only, no money (D3)."""
    rows = selectors.supplier_options(
        clean_q(request.GET.get("q")), int_or_none(request.GET.get("keep"))
    )
    return protect(JsonResponse(option_page(rows, request.GET.get("page"))), form=False)


@require_role(Role.OWNER)
@require_GET
def purchase_credit_hint(request: HttpRequest) -> HttpResponse:
    """Owner only: the fragment under the bill total, "Supplier credit €x will be used", for the
    supplier chosen on the new-purchase form (`?supplier=<id>`; empty when it has no credit)."""
    credit = _credit_for(int_or_none(request.GET.get("supplier")))
    return protect(render(request, "portal/purchases/_credit_hint.html", {"credit": credit}))


def _note_rate_jumps(
    request: HttpRequest, purchase_id: int, purchase_date: Any, priced: set[int] | None = None
) -> None:
    """Owner only (S2): a note after saving when a new lot costs 10 % or more above the last one.
    It carries a count, never an amount. Products whose selling price was just set on the same
    form are left out (the owner has already looked at them)."""
    if not is_owner(request):
        return
    jumps = dict(rates.purchase_jumps(purchase_id, purchase_date))
    for variant_id in priced or ():
        jumps.pop(variant_id, None)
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
        "include_vat": _rates_mode(request),
        "q": q,
    }
    return render(request, "portal/purchases/_find.html", context)


def _rates_mode(request: HttpRequest) -> bool:
    """The IVA mode of the form asking (its rates are typed with or without IVA): `vat=1|0`,
    else the shop setting."""
    vat = request.GET.get("vat")
    return vat == "1" if vat in ("0", "1") else get_settings().purchase_rates_include_vat


@require_role(*PORTAL_ROLES)
@require_GET
def purchase_line(request: HttpRequest) -> HttpResponse:
    variant_id = int_or_none(request.GET.get("variant"))
    variants = _variant_map([variant_id])
    info = variants.get(variant_id or 0)
    if info is None:
        raise Http404("No such variant")
    owner = is_owner(request)
    include_vat = _rates_mode(request)
    # owner only (S2): the last rate of the variant, typed in for the form's IVA mode (a rate of
    # the other mode is only shown, never typed in: the two are not comparable)
    same = selectors.last_unit_cost(variant_id, includes_vat=include_vat) if owner else None  # type: ignore[arg-type]
    hint = same or (selectors.last_unit_cost(variant_id) if owner else None)  # type: ignore[arg-type]
    price = _money_text(info.get("price")) if owner else ""
    line = {
        **info,
        "line_id": None,
        "qty": "1",
        "unit_cost": f"{same.unit_cost:.2f}" if same else "",
        "sale": price,
        "sale_was": price,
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
        "include_vat": include_vat,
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
    # plan-021: units sent back to the supplier (live returns), quantities only: staff see them too
    returned = selectors.returned_qty_by_line(purchase_id)
    lines = [
        {**dress(ln), "rate_jump": jumps.get(ln["variant_id"]), "returned": returned.get(ln["id"])}
        for ln in lines_qs
        if ln["voided_at"] is None or (voided and ln["voided_at"] == header["voided_at"])
    ]
    total = selectors.totals_with_cost([purchase_id])[purchase_id] if show_money else None
    can_change = not voided and _may_edit(header, user)
    confirmed = header["confirmed_at"] is not None
    # plan-018: amounts and payments only for D3 viewers; others see the state mark alone
    pay = selectors.pay_summary_with_cost([purchase_id])[purchase_id] if show_money else None
    # plan-020: a part of a supplier payment has no Void link for anyone. The owner reads whose
    # payment it is (date, total, purchases) with a link; staff only "Part of a supplier payment".
    parts = (
        {a["payment_id"]: a for a in credit_selectors.purchase_allocations_with_cost(purchase_id)}
        if owner and show_money
        else {}
    )
    purchase_returns = selectors.purchase_returns_with_cost(purchase_id) if owner else []
    alloc_ids = credit_selectors.allocation_ids(purchase_id) if show_money else set()
    payments = (
        [
            {
                **py,
                # the RET number rides in the reference of a return credit: owner only, and
                # only once (the "From return RET-..." link already says it)
                "reference": ""
                if py["method"] == SupplierPayMethod.RETURN_CREDIT
                and (not owner or (parts.get(py["id"]) or {}).get("origin") == "return")
                else py["reference"],
                "method_label": texts.method_label(py["method"]),
                "is_alloc": py["id"] in alloc_ids,
                "alloc": parts.get(py["id"]) if owner else None,
            }
            for py in selectors.payments_with_cost(purchase_id)
        ]
        if show_money
        else []
    )
    need_bill = bool(pay) and not header["rates_include_vat"] and pay["bill_total"] is None
    history = []
    if owner:  # what changed, old -> new, named (owner 2026-12-23)
        logged = list(selectors.history(purchase_id))
        names = history_names(selectors.history_refs(logged))
        history = [
            {
                "at": h["at"],
                "who": h["actor_name"],
                "items": texts.history_items(h["action"], h["data"], names),
            }
            for h in logged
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
        # plan-019: a confirmed purchase is never edited; only the owner may still void it.
        # Payments keep the plan-018 rule (can_change) either way.
        "can_edit": can_change and not confirmed,
        "can_confirm": can_change and not confirmed,
        # the confirm dialog on this page posts this stamp (a stale page is refused, as on the
        # confirm page, which stays for a direct load or no JS)
        "confirm_stamp": header["updated_at"].isoformat(),
        "can_void": can_change and (not confirmed or owner),
        "edit_until": edit_until,
        "history": history,
        "is_owner": owner,
        "pcs": sum(ln["qty"] for ln in lines),
        "pay": pay,
        "payments": payments,
        "purchase_returns": purchase_returns,
        "need_bill": need_bill,
        "can_pay": can_change and bool(pay) and pay["due"] > 0 and not need_bill,
        "pay_url": _pay_url(header, owner),
        "due_mark": not voided and header["pay_state"] in DUE_STATES,
    }
    # payments, references and costs: never cached (a shared shop PC, Back after a logout); with
    # the confirm dialog the page holds a POST form, so it needs `same-origin` (CSRF Origin)
    return protect(
        render(request, "portal/purchases/detail.html", context), form=context["can_confirm"]
    )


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
        edit=True,  # no credit hint on an edit: its credit is already placed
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
        if header["confirmed_at"] is not None:
            messages.error(request, _("This purchase is confirmed and can no longer be edited."))
            return redirect(_detail_url(purchase_id))
        if not _may_edit(header, user):
            return _closed(request, header)
        live = [ln for ln in selectors.lines_with_cost(purchase_id) if ln["voided_at"] is None]
        variants = _variant_map([ln["variant_id"] for ln in live])
        owner = is_owner(request)

        def shown_price(variant_id: int) -> str:
            return _money_text((variants.get(variant_id) or {}).get("price")) if owner else ""

        rows = [
            LineRow(
                line_id=ln["id"],
                variant_id=ln["variant_id"],
                qty=str(ln["qty"]),
                unit_cost=f"{ln['unit_cost']:.2f}",
                sale=shown_price(ln["variant_id"]),
                sale_was=shown_price(ln["variant_id"]),
            )
            for ln in live
        ]
        form = PurchaseHeaderForm(
            edit=True,
            initial={
                "loaded_at": header["updated_at"].isoformat(),
                "date": header["date"],
                "supplier": header["supplier_id"] or "",
                "invoice_ref": header["invoice_ref"],
                "note": header["note"],
                "bill_total": selectors.pay_summary_with_cost([purchase_id])[purchase_id][
                    "bill_total"
                ],
            },
        )
        ctx = _edit_context(request, header, form, _line_views(rows, variants, used, used_ids))
        return protect(render(request, template, ctx))

    owner = is_owner(request)
    form = PurchaseHeaderForm(request.POST, edit=True)
    rows, complete = read_lines(request.POST, edit=True, with_sale=owner)
    valid = form.is_valid()
    variants = _variant_map([r.variant_id for r in rows])

    def reply(status: int, **extra: Any) -> HttpResponse:
        lines = _line_views(rows, variants, used, used_ids)
        ctx = _edit_context(request, header, form, lines, **extra)
        return protect(render(request, template, ctx, status=status))

    if not complete:
        return reply(422, error_lines=[_(_INCOMPLETE)])
    if not valid or any(r.errors for r in rows):
        return reply(422)
    sales = _sale_items(rows) if owner else []
    if _sale_errors_on_rows(rows, sales, user):
        return reply(422)
    data = form.cleaned_data
    # what a changed selling price names as its source, also when the purchase itself is unchanged
    source: Any = {"purchase_id": purchase_id, "purchase_number": header["number"]}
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
            bill_total=data["bill_total"],
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except NothingChangedError:
        # only selling prices changed (or nothing at all): the purchase itself stays as it was
        _priced, said = _apply_sales(request, user, sales, variants, **source)
        if not said:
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
    _apply_sales(request, user, sales, variants, **source)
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
        # plan-018: the payments this void takes with it; amounts only while the viewer may see
        # them (checked when the page is drawn, also on a POST error after the window closed)
        payments = (
            [py for py in selectors.payments_with_cost(purchase_id) if py["voided_at"] is None]
            if _may_see_costs(header, user)
            else []
        )
        ctx = {
            "p": header,
            "form": form,
            "lines": lines,
            "payments": payments,
            "is_owner": is_owner(request),
            "action": reverse("portal:purchase_void", kwargs={"purchase_id": purchase_id}),
            "back_url": _detail_url(purchase_id),
            "error_lines": [],
            **extra,
        }
        return protect(render(request, template, ctx, status=status))  # payments: never cached

    if request.method != "POST":
        if header["voided_at"] is not None:
            messages.error(request, _("This purchase was voided."))
            return redirect(_detail_url(purchase_id))
        if not _may_edit(header, user):
            return _closed(request, header)
        if header["confirmed_at"] is not None and not is_owner(request):
            messages.error(request, _("Only the owner can void a confirmed purchase."))
            return redirect(_detail_url(purchase_id))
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


# ---- confirm (plan-019) -------------------------------------------------------------------------


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def purchase_confirm(request: HttpRequest, purchase_id: int) -> HttpResponse:
    """Lock a purchase against edits. GET shows what confirming means; POST confirms."""
    user = current_user(request)
    header = _header_or_404(purchase_id)
    template = "portal/purchases/confirm.html"

    def reply(form: ConfirmForm, status: int = 200, **extra: Any) -> HttpResponse:
        ctx = {
            "p": header,
            "form": form,
            "is_owner": is_owner(request),
            "action": reverse("portal:purchase_confirm", kwargs={"purchase_id": purchase_id}),
            "back_url": _detail_url(purchase_id),
            "error_lines": [],
            **extra,
        }
        return render(request, template, ctx, status=status)

    if request.method != "POST":
        if header["voided_at"] is not None:
            messages.error(request, _("This purchase was voided."))
            return redirect(_detail_url(purchase_id))
        if header["confirmed_at"] is not None:
            messages.info(request, _("This purchase is already confirmed."))
            return redirect(_detail_url(purchase_id))
        if not _may_edit(header, user):
            return _closed(request, header)
        return reply(ConfirmForm(initial={"loaded_at": header["updated_at"].isoformat()}))

    form = ConfirmForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    try:
        confirm_purchase(purchase_id, actor=user, loaded_at=form.cleaned_data["loaded_at"])
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        lines = [texts.translate(m) for v in exc.errors.values() for m in v]
        return reply(form, 422, error_lines=lines)
    except StaleEditError as exc:
        # the purchase changed (an edit or a payment): show it again with a fresh stamp
        fresh = _header_or_404(purchase_id)
        stamp = fresh["updated_at"].isoformat()
        return reply(ConfirmForm(initial={"loaded_at": stamp}), 409, error_lines=_banner(exc))
    except StockError as exc:
        return reply(form, _status_for(exc), error_lines=_banner(exc))
    messages.success(request, _("Purchase confirmed. It can no longer be edited."))
    return redirect(_detail_url(purchase_id))
