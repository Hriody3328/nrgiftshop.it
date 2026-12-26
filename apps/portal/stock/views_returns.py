"""Purchase returns (plan-021): goods back to the supplier, as supplier credit. Owner only (D3: the
lot picker shows purchase rates).

Thin: forms check shape, `apps.stock` services own the rules, locks and audit rows, selectors read.
Every response is `protect()`ed (never cached); every page with a POST form sends `same-origin`."""

from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext, pgettext_lazy
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core.templatetags.shop_format import money
from apps.portal.orders.views import protect
from apps.stock.errors import (
    LockedError,
    PermissionDeniedError,
    StockError,
    ValidationFailed,
)
from apps.stock.models import PurchaseReturn, Supplier
from apps.stock.selectors import purchases as purchase_selectors
from apps.stock.selectors import returns as selectors
from apps.stock.services.returns import ReturnLineInput, receive_return, void_return

from . import texts
from .forms import clean_q, int_or_none, today
from .forms_returns import (
    ReturnHeaderForm,
    ReturnRow,
    ReturnVoidForm,
    apply_return_errors,
    read_return_rows,
)
from .pager import numbered_pager, option_page, paginate, query_string
from .present import banner, current_user, dress, history_names, status_for
from .views_purchases import _fields_errors, _with_query

OWNER = (Role.OWNER,)
_INCOMPLETE = "The form is incomplete. Reload the page and try again."
CREDIT_WARN_FACTOR = Decimal("1.25")  # Q5: a typed total above 1.25 x the lines gets a warning
_RATES_CHANGED = "The rates changed. Open the list again."
# the list's filter cards: (show, label, icon); "" is All
RETURN_CHIPS = (
    ("", gettext_lazy("All"), "layers"),
    ("month", gettext_lazy("This month"), "clock"),
    ("live", gettext_lazy("Live"), "check"),
    ("voided", pgettext_lazy("purchases filter", "Voided"), "undo"),
)


# ---- helpers ------------------------------------------------------------------------------------


def _detail_url(return_id: int) -> str:
    return reverse("portal:purchase_return_detail", kwargs={"return_id": return_id})


def _rate_text(value: Any) -> str:
    return f"{value:.2f}"


def _lot_groups(rows: Any) -> list[dict[str, Any]]:
    """Consecutive lots of one variant become one group: a product with its purchase lots."""
    groups: list[dict[str, Any]] = []
    for raw in rows:
        row = dress(raw)
        if not groups or groups[-1]["variant_id"] != row["variant_id"]:
            groups.append(
                {
                    "variant_id": row["variant_id"],
                    "name": row["name"],
                    "label": row["label"],
                    "sku": row["sku"],
                    "thumb_url": row["thumb_url"],
                    "offline": not row["product_active"],
                    "lots": [],
                }
            )
        groups[-1]["lots"].append(row)
    return groups


def _stale_rate(info: dict[str, Any], rate_seen: str | None) -> str | None:
    """ "Rate changed: was €Y, now €X." when the rate the page showed is not the lot's rate now."""
    if rate_seen is None:
        return None
    try:
        seen = Decimal(rate_seen)
    except ArithmeticError:
        return None
    if seen == info["unit_cost"]:
        return None
    return _("Rate changed: was %(was)s, now %(now)s.") % {
        "was": money(seen),
        "now": money(info["unit_cost"]),
    }


def _line_view(
    lot: dict[str, Any], qty: str, errors: dict[str, list[str]], rate_seen: str | None = None
) -> dict[str, Any]:
    """One return line for `_line.html` from a picker row. A posted `rate_seen` that differs from
    the lot's rate now is marked on the line: the new rate is never taken in silently."""
    info = dress(lot)
    errors = {k: list(v) for k, v in errors.items()}
    changed = _stale_rate(info, rate_seen)
    if changed and not errors.get("rate_seen"):
        errors["rate_seen"] = [changed]
    else:
        changed = None
    return {
        "lot_id": info["lot_id"],
        "variant_id": info["variant_id"],
        "name": info["name"],
        "label": info["label"],
        "sku": info["sku"],
        "thumb_url": info["thumb_url"],
        "purchase_number": info["purchase_number"],
        "purchase_date": info["purchase_date"],
        "rate": _rate_text(info["unit_cost"]),
        "excl_vat": not info["cost_includes_vat"],
        "lot_max": info["qty_left"],
        "variant_free": info["variant_free"],
        "qty": qty,
        "errors": errors,
        "rate_changed": changed is not None,
        "missing": False,
    }


def _missing_line(row: ReturnRow) -> dict[str, Any]:
    """A posted line whose lot can no longer be returned (used up, voided, another supplier)."""
    errors = {k: list(v) for k, v in row.errors.items()}
    errors.setdefault("lot", []).append(_("This stock cannot be returned any more. Remove it."))
    return {
        "lot_id": row.lot_id if row.lot_id is not None else "",
        "variant_id": "",
        "name": _("Stock not available"),
        "label": "",
        "sku": "",
        "thumb_url": "",
        "purchase_number": "",
        "purchase_date": None,
        "rate": row.rate_seen,
        "excl_vat": False,
        "lot_max": 0,
        "variant_free": 0,
        "qty": row.qty,
        "errors": errors,
        "rate_changed": False,
        "missing": True,
    }


def _line_views(rows: list[ReturnRow], supplier_id: int | None) -> list[dict[str, Any]]:
    """The posted lines for the form again, with the lots' CURRENT rates and limits (one query)."""
    ids = [r.lot_id for r in rows if r.lot_id]
    lots = selectors.return_lots_with_cost(ids, supplier_id) if supplier_id and ids else {}
    return [
        _line_view(lots[r.lot_id], r.qty, r.errors, r.rate_seen)
        if r.lot_id in lots
        else _missing_line(r)
        for r in rows
    ]


# ---- list ---------------------------------------------------------------------------------------


@require_role(*OWNER)
@require_GET
def purchase_return_list(request: HttpRequest) -> HttpResponse:
    user = current_user(request)
    q = clean_q(request.GET.get("q"))
    supplier_id = int_or_none(request.GET.get("supplier"))
    show = request.GET.get("show", "")
    legacy = request.GET.get("voided", "")  # older links: voided=0 / voided=1
    if not show and legacy in ("0", "1"):
        show = "voided" if legacy == "1" else "live"
    if show not in selectors.RETURN_SHOWS:
        show = ""
    day = today()
    qs = selectors.return_list_with_cost(
        q,
        supplier_id,
        {"live": False, "voided": True}.get(show),
        month_of=day if show == "month" else None,
    )
    page, per_page = paginate(user, qs, "purchase_returns", request.GET.get("page"))
    list_url = reverse("portal:purchase_return_list")
    base = {"q": q, "supplier": supplier_id, "show": show}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    counts = selectors.return_show_counts(q, supplier_id, today=day)
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": counts.get(value or "all", 0),
            "url": _with_query(list_url, query_string(base, show=value)),
            "on": show == value,
        }
        for value, label, icon in RETURN_CHIPS
    ]
    context = {
        "rows": list(page.object_list),
        "page": page,
        "pager": numbered_pager(
            page, link, key="purchase_returns", per_page=per_page, next_url=link(None)
        ),
        "q": q,
        "supplier_id": supplier_id,
        "show": show,
        "chips": chips,
        "month": selectors.month_credit_with_cost(day),
        "suppliers": list(selectors.return_filter_suppliers(supplier_id)),
        "has_filters": bool(q or supplier_id or show),
        "list_url": list_url,
    }
    return protect(render(request, "portal/purchase_returns/list.html", context), form=False)


# ---- new ----------------------------------------------------------------------------------------


def _sheet_groups(supplier_id: int, q: str) -> tuple[list[dict[str, Any]], bool]:
    """The sheet's lots grouped by product, and whether the list was cut at the limit."""
    found = list(selectors.returnable_lots_with_cost(supplier_id, q, selectors.PICKER_LIMIT + 1))
    cut = len(found) > selectors.PICKER_LIMIT
    return _lot_groups(found[: selectors.PICKER_LIMIT]), cut


def _form_context(
    request: HttpRequest, form: ReturnHeaderForm, lines: list[dict[str, Any]], **extra: Any
) -> dict[str, Any]:
    chosen = form["supplier"].value()
    supplier_id = int_or_none(str(chosen)) if chosen not in (None, "") else None
    groups, cut = _sheet_groups(supplier_id, "") if supplier_id else ([], False)
    action = reverse("portal:purchase_return_new")
    return {
        "form": form,
        "lines": lines,
        # the dropdown's one server-drawn option (the rest: purchase_return_supplier_options)
        "supplier": selectors.return_supplier_option(supplier_id),
        "supplier_id": supplier_id,
        "groups": groups,
        "cut": cut,
        "limit": selectors.PICKER_LIMIT,
        "mode": ("results" if groups else "empty") if supplier_id else "nosupplier",
        "action": action,
        "back_url": reverse("portal:purchase_return_list"),
        "error_lines": [],
        "is_owner": True,
        **extra,
    }


@require_role(*OWNER)
@require_http_methods(["GET", "POST"])
def purchase_return_new(request: HttpRequest) -> HttpResponse:
    template = "portal/purchase_returns/form.html"
    if request.method != "POST":
        wanted = int_or_none(request.GET.get("supplier"))
        known = bool(wanted) and selectors.return_suppliers().filter(pk=wanted).exists()
        form = ReturnHeaderForm(
            initial={"entry_key": uuid4(), "date": today(), "supplier": wanted if known else ""}
        )
        return protect(render(request, template, _form_context(request, form, [])))

    user = current_user(request)
    form = ReturnHeaderForm(request.POST)
    rows, complete = read_return_rows(request.POST)
    valid = form.is_valid()
    chosen = int_or_none(request.POST.get("supplier"))

    def reply(status: int, **extra: Any) -> HttpResponse:
        lines = _line_views(rows, chosen)
        marked = [ln for ln in lines if ln["rate_changed"]]
        texts_ = list(extra.pop("error_lines", []))
        if status == 409 and marked:
            texts_ = [t for t in texts_ if t != _(_RATES_CHANGED)]
            texts_.insert(0, _("A rate changed: check the marked lines, then save."))
        if not texts_ and any(ln["errors"] for ln in lines):
            texts_ = [_("Check the marked lines.")]
        ctx = _form_context(request, form, lines, error_lines=texts_, **extra)
        return protect(render(request, template, ctx, status=status))

    def fresh_key() -> None:
        form.data = form.data.copy()  # type: ignore[assignment]
        form.data["entry_key"] = str(uuid4())

    if not complete:
        return reply(422, error_lines=[_(_INCOMPLETE)])
    if not valid or any(r.errors for r in rows):
        return reply(422, error_lines=[] if rows else [_("Add the stock you send back.")])
    data = form.cleaned_data
    try:
        ret, created = receive_return(
            actor=user,
            entry_key=data["entry_key"],
            supplier_id=data["supplier"],
            date=data["date"],
            credit_ref=data["credit_ref"],
            note=data["note"],
            lines=[ReturnLineInput(r.lot_id, r.qty_value, r.rate_value) for r in rows],  # type: ignore[arg-type]
            credit_total=data["credit_total"],
        )
    except Supplier.DoesNotExist as exc:
        raise Http404("No such supplier") from exc
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        rest = apply_return_errors(rows, exc.errors)
        return reply(422, error_lines=_fields_errors(form, rest))
    except StockError as exc:  # stale rates, reserved units, locked, duplicate entry: 409
        fresh_key()
        return reply(status_for(exc), error_lines=banner(exc))
    if not created:
        messages.info(request, _("Already saved."))
        return redirect(_detail_url(ret.pk))
    pcs = sum(r.qty_value or 0 for r in rows)
    messages.success(
        request,
        ngettext(
            "Saved %(number)s: %(n)d line, %(q)d pcs",
            "Saved %(number)s: %(n)d lines, %(q)d pcs",
            len(rows),
        )
        % {"number": ret.number, "n": len(rows), "q": pcs},
    )
    lines_total = sum((r.qty_value * r.rate_value for r in rows), Decimal("0.00"))  # type: ignore[operator]
    if ret.credit_total > CREDIT_WARN_FACTOR * lines_total:
        messages.warning(
            request,
            _("The credit total %(total)s is much more than the goods cost (%(lines)s). Check it.")
            % {"total": money(ret.credit_total), "lines": money(lines_total)},
        )
    return redirect(_detail_url(ret.pk))


# ---- the sheet and a line -----------------------------------------------------------------------


@require_role(*OWNER)
@require_GET
def purchase_return_supplier_options(request: HttpRequest) -> HttpResponse:
    """The return form's supplier dropdown loads its options from here, 20 at a time
    (static/portal/combo.js, `data-combo-src`): suppliers with stock to take back whose name holds
    `q`, plus `keep` (the supplier the form already chose). `?q=&page=&keep=` -> {results:
    [{id, name}], page, pages, total}."""
    rows = selectors.return_supplier_options(
        clean_q(request.GET.get("q")), int_or_none(request.GET.get("keep"))
    )
    return protect(JsonResponse(option_page(rows, request.GET.get("page"))), form=False)


@require_role(*OWNER)
@require_GET
def purchase_return_lots(request: HttpRequest) -> HttpResponse:
    """The sheet's list: the chosen supplier's purchase lots with stock, by product (`?supplier`,
    `?q` = name, SKU or purchase number)."""
    supplier_id = int_or_none(request.GET.get("supplier"))
    q = clean_q(request.GET.get("q"), 60)
    groups: list[dict[str, Any]] = []
    cut = False
    if supplier_id is None:
        mode = "nosupplier"
    elif len(q) == 1:
        mode = "short"
    else:
        groups, cut = _sheet_groups(supplier_id, q)
        mode = "results" if groups else ("none" if q else "empty")
    context = {
        "mode": mode,
        "groups": groups,
        "cut": cut,
        "limit": selectors.PICKER_LIMIT,
        "supplier_id": supplier_id,
        "q": q,
    }
    return protect(render(request, "portal/purchase_returns/_lots.html", context), form=False)


@require_role(*OWNER)
@require_GET
def purchase_return_line(request: HttpRequest) -> HttpResponse:
    """One line for a picked lot (`?lot&supplier`); 404 when that lot cannot be returned to that
    supplier (another supplier's, used up, voided, or none of its units free)."""
    lot_id = int_or_none(request.GET.get("lot"))
    supplier_id = int_or_none(request.GET.get("supplier"))
    if lot_id is None or supplier_id is None:
        raise Http404("No such lot")
    lot = selectors.return_lot_with_cost(lot_id, supplier_id)
    if lot is None:
        raise Http404("No such lot")
    line = _line_view(lot, "1", {})
    return protect(
        render(request, "portal/purchase_returns/_line.html", {"line": line}), form=False
    )


# ---- detail -------------------------------------------------------------------------------------


def _detail_or_404(return_id: int) -> dict[str, Any]:
    detail = selectors.return_detail_with_cost(return_id)
    if detail is None:
        raise Http404("No such return")
    return detail


@require_role(*OWNER)
@require_GET
def purchase_return_detail(request: HttpRequest, return_id: int) -> HttpResponse:
    ret = _detail_or_404(return_id)
    lines = [dress(ln) for ln in ret["lines"]]
    logged = list(selectors.return_history(return_id))
    names = history_names(purchase_selectors.history_refs(logged))
    history = [
        {
            "at": h["at"],
            "who": h["actor_name"],
            "items": texts.return_history_items(h["action"], h["data"], names),
        }
        for h in logged
    ]
    context = {
        "r": ret,
        "lines": lines,
        "history": history,
        "voided": ret["voided_at"] is not None,
        "used": sum((a["amount"] for a in ret["allocations"]), Decimal("0.00")),
    }
    return protect(render(request, "portal/purchase_returns/detail.html", context), form=False)


# ---- void ---------------------------------------------------------------------------------------


@require_role(*OWNER)
@require_http_methods(["GET", "POST"])
def purchase_return_void(request: HttpRequest, return_id: int) -> HttpResponse:
    user = current_user(request)
    ret = _detail_or_404(return_id)
    template = "portal/purchase_returns/void.html"
    back = _detail_url(return_id)

    def reply(form: ReturnVoidForm, status: int = 200, **extra: Any) -> HttpResponse:
        ctx = {
            "r": ret,
            "form": form,
            "reopen": ret["allocations"],
            "lines": [dress(ln) for ln in ret["lines"]],
            "action": reverse("portal:purchase_return_void", kwargs={"return_id": return_id}),
            "back_url": back,
            "supplier_url": reverse(
                "portal:supplier_edit", kwargs={"supplier_id": ret["supplier_id"]}
            ),
            "error_lines": [],
            "blocked": False,
            **extra,
        }
        return protect(render(request, template, ctx, status=status))

    if ret["voided_at"] is not None:
        messages.error(request, _("This return was voided."))
        return redirect(back)
    if request.method != "POST":
        return reply(ReturnVoidForm())
    form = ReturnVoidForm(request.POST)
    if not form.is_valid():
        return reply(form, 422)
    try:
        result = void_return(return_id, actor=user, reason=form.cleaned_data["reason"])
    except PurchaseReturn.DoesNotExist as exc:
        raise Http404("No such return") from exc
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        translated = {k: [texts.translate(m) for m in v] for k, v in exc.errors.items()}
        return reply(form, 422, error_lines=_fields_errors(form, translated))
    except LockedError as exc:  # a refund needs this credit: void the refund first
        return reply(form, 409, error_lines=banner(exc), blocked=True)
    except StockError as exc:
        return reply(form, status_for(exc), error_lines=banner(exc))
    if not result.voided:
        messages.info(request, _("This return was voided already."))
        return redirect(back)
    messages.success(request, _("Return voided."))
    if result.reopened:
        n = len(result.reopened)
        messages.info(
            request,
            ngettext(
                "%(n)d purchase owes money again.",
                "%(n)d purchases owe money again.",
                n,
            )
            % {"n": n},
        )
    return redirect(back)


__all__ = [
    "purchase_return_detail",
    "purchase_return_line",
    "purchase_return_list",
    "purchase_return_lots",
    "purchase_return_new",
    "purchase_return_void",
]
