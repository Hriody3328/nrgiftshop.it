"""Bulk actions on selected products: activate / deactivate (owner, staff) and the owner-only
two-step price change (preview, then confirm with a signed token)."""

from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue.errors import (
    CatalogueError,
    PriceChangedError,
    PriceTokenError,
    TooManyIdsError,
    ValidationFailed,
)
from apps.catalogue.services import bulk

from ..forms.products import BulkPriceForm, parse_ids
from ._common import current_user, deny_if_forbidden, error_lines, safe_next, status_for

LIST_URL = "portal:product_list"


def _ids(request: HttpRequest, source: Any) -> list[int]:
    return parse_ids(source.getlist("ids"), limit=bulk.MAX_BULK)


def _summary(result: bulk.BulkResult) -> str:
    text = _("%(n)d done") % {"n": len(result.done)}
    if result.skipped:
        reasons = "; ".join(dict.fromkeys(reason for _pk, reason in result.skipped))
        text += ", " + _("%(m)d skipped: %(why)s") % {"m": len(result.skipped), "why": reasons}
    return text


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_bulk(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    action = request.POST.get("action", "")
    if action not in ("activate", "deactivate"):
        return HttpResponseBadRequest("Unknown action.")
    try:
        ids = _ids(request, request.POST)
    except (ValueError, OverflowError):
        return HttpResponseBadRequest("Invalid or too many ids (at most 200).")
    target = safe_next(request, reverse(LIST_URL))
    try:
        result = bulk.bulk_set_active(ids, action == "activate", actor=current_user(request))
    except TooManyIdsError:
        return HttpResponseBadRequest("At most 200 products at once.")
    except CatalogueError as exc:
        deny_if_forbidden(exc)
        messages.error(request, " ".join(error_lines(exc)))
        return redirect(target)
    level = messages.WARNING if result.skipped and not result.done else messages.SUCCESS
    messages.add_message(request, level, _summary(result))
    return redirect(target)


# --- price change (owner) -----------------------------------------------


def _price_page(
    request: HttpRequest,
    form: BulkPriceForm,
    ids: list[int],
    *,
    preview: bulk.PricePreview | None = None,
    status: int = 200,
    lines: list[str] | None = None,
) -> HttpResponse:
    context = {
        "form": form,
        "ids": ids,
        "ids_text": ",".join(str(i) for i in ids),
        "preview": preview,
        "error_lines": lines or [],
        "list_url": reverse(LIST_URL),
    }
    return render(request, "portal/products/bulk_price.html", context, status=status)


@require_role(Role.OWNER)
def product_bulk_price(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    source = request.POST if request.method == "POST" else request.GET
    try:
        ids = _ids(request, source)
    except (ValueError, OverflowError):
        return HttpResponseBadRequest("Invalid or too many ids (at most 200).")
    if not ids:
        messages.error(request, _("Select at least one product first."))
        return redirect(reverse(LIST_URL))
    if request.method != "POST":
        return _price_page(request, BulkPriceForm(), ids)

    form = BulkPriceForm(request.POST)
    if not form.is_valid():
        return _price_page(request, form, ids, status=422)
    actor = current_user(request)
    data = form.cleaned_data
    confirming = request.POST.get("step") == "confirm"
    lines: list[str] = []
    status = 200
    if confirming:
        try:
            changed = bulk.apply_price_change(data["token"], actor=actor)
        except PriceTokenError as exc:
            lines, status = error_lines(exc), 409
        except PriceChangedError as exc:
            lines, status = error_lines(exc), 409
        except CatalogueError as exc:
            deny_if_forbidden(exc)
            lines, status = error_lines(exc), status_for(exc)
        else:
            messages.success(request, _("%(n)d prices changed.") % {"n": changed})
            return redirect(safe_next(request, reverse(LIST_URL)))
    try:
        preview = bulk.preview_price_change(
            ids,
            mode=data["mode"],
            value=data["value"],
            clear_compare_at=data["clear_compare_at"],
            actor=actor,
        )
    except TooManyIdsError:
        return HttpResponseBadRequest("At most 200 products at once.")
    except ValidationFailed as exc:
        return _price_page(request, form, ids, status=422, lines=error_lines(exc))
    except CatalogueError as exc:
        deny_if_forbidden(exc)
        return _price_page(request, form, ids, status=status_for(exc), lines=error_lines(exc))
    if preview.has_conflicts and status == 200:
        status = 422
    return _price_page(request, form, ids, preview=preview, status=status, lines=lines)
