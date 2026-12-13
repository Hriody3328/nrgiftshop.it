"""The one-tap price from the rate panel on the stock card (F10), owner only (S4).

POST `price` + `expected_price` (the price the panel showed). 302 back to the card on success;
409 when the price changed meanwhile; 422 when the catalogue refuses the price (for example a
compare-at price that is not above it). Both failures re-render the card with the message.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue.models import Variant
from apps.stock.errors import (
    NothingChangedError,
    PermissionDeniedError,
    StaleEditError,
    StockError,
    ValidationFailed,
)
from apps.stock.services.pricing import apply_suggested_price

from . import rates
from .forms_adjust import PriceForm
from .present import banner, current_user
from .views_adjust import put_service_errors
from .views_stock import render_card


@require_role(Role.OWNER)
@require_POST
def stock_price(request: HttpRequest, variant_id: int) -> HttpResponse:
    form = PriceForm(request.POST)
    typed = request.POST.get("price", "")[:20]

    def fail(status: int, *, lines: list[str], stale: bool = False) -> HttpResponse:
        panel = rates.panel(
            variant_id,
            price_value=typed,
            errors=lines,
            field_errors=[
                str(e) for key in ("price", "expected_price") for e in form.errors.get(key, [])
            ],
            stale=stale,
        )
        return render_card(request, variant_id, status=status, rate=panel)

    if not form.is_valid():
        return fail(422, lines=[])
    try:
        apply_suggested_price(
            variant_id,
            actor=current_user(request),
            price=form.cleaned_data["price"],
            expected_price=form.cleaned_data["expected_price"],
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except Variant.DoesNotExist as exc:
        raise Http404("No such variant") from exc
    except NothingChangedError:
        messages.info(request, _("Nothing changed."))
        return redirect("portal:stock_card", variant_id=variant_id)
    except ValidationFailed as exc:
        return fail(422, lines=put_service_errors(form, exc.errors))
    except StockError as exc:
        return fail(409, lines=banner(exc), stale=isinstance(exc, StaleEditError))
    messages.success(request, _("Price updated."))
    return redirect("portal:stock_card", variant_id=variant_id)
