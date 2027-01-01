"""A customer asks to return items of their own online order (plan-012 slice B)."""

from typing import Any
from uuid import uuid4

from django.contrib import messages
from django.core.files.storage import default_storage
from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.orders import return_selectors
from apps.orders.errors import DuplicateEntry, OrderError, TransitionRefused, ValidationFailed
from apps.orders.models import Order
from apps.orders.services.returns_customer import request_return
from apps.storefront.decorators import customer_required
from apps.storefront.forms_returns import ReturnRequestForm

from .account import _user, page, see_other, write_limited
from .account_orders import HOUR, _own_order

RETURN_LIMIT = 5  # return requests per hour per account


def _text(message: str) -> str:
    """A service message in the page's language, with its values."""
    params = getattr(message, "params", None)
    return _(str(message)) % params if params else _(str(message))


def _form(order: Order, data: Any = None) -> ReturnRequestForm:
    lines = return_selectors.returnable_lines(order, language=get_language() or "it")
    form = ReturnRequestForm(data, lines=lines, initial={"entry_key": uuid4()})
    form.all_lines = lines  # type: ignore[attr-defined]
    return form


def _rows(form: ReturnRequestForm) -> list[dict[str, Any]]:
    """Every line still on the order: the ones that can go back with their list of quantities (a
    single product starts at 1 piece), the others greyed with the reason."""
    single = len(form.lines) == 1
    rows = []
    for ln in form.all_lines:  # type: ignore[attr-defined]
        name = f"qty_{ln.order_line_id}"
        field = form.fields.get(name)
        value = str(form.data.get(name, "")) if form.is_bound else ("1" if single else "0")
        rows.append(
            {
                "line": ln,
                "thumb": default_storage.url(ln.thumb) if ln.thumb else "",
                "name": name,
                "choices": [str(n) for n in range(ln.left + 1)] if field else [],
                "value": value,
                "error": form.errors.get(name, [""])[0] if form.is_bound else "",
            }
        )
    return rows


def _show(
    request: HttpRequest, order: Order, form: ReturnRequestForm, *, status: int = 200
) -> HttpResponse:
    ctx = {
        "nav": "orders",
        "order": order,
        "form": form,
        "rows": _rows(form),
        "until": return_selectors.window_end(order),
        "order_url": reverse("storefront:order", args=[order.number]),
    }
    return page(request, "storefront/orders/return_request.html", ctx, status=status)


def _closed(request: HttpRequest, order: Order) -> HttpResponse:
    if return_selectors.has_open_request(order):
        text = _("A return of this order is already open.")
    else:
        text = _("A return cannot be asked for this order here. Contact us.")
    messages.info(request, text)
    return see_other(reverse("storefront:order", args=[order.number]))


@customer_required
@require_http_methods(["GET", "HEAD", "POST"])
def return_request(request: HttpRequest, number: str) -> HttpResponse:
    found = _own_order(request, number)
    order_url = reverse("storefront:order", args=[found.number])
    if request.method != "POST":
        if not return_selectors.can_request_return(found):
            return _closed(request, found)
        return _show(request, found, _form(found))
    form = _form(found, request.POST)
    if not form.is_valid():
        if not return_selectors.can_request_return(found):  # e.g. sent twice, or too late
            return _closed(request, found)
        return _show(request, found, form, status=422)
    # a form with a mistake costs nothing: only complete requests count
    limited = write_limited(request, "order:return", RETURN_LIMIT, HOUR)
    if limited is not None:
        return limited
    data = form.cleaned_data
    try:
        ret, created = request_return(
            customer=_user(request),
            order_id=found.pk,
            entry_key=data["entry_key"],
            lines=form.asks(),
            reason=data["reason"],
            note=data["note"],
        )
    except ValidationFailed as exc:
        for texts in exc.errors.values():
            for text in texts:
                form.add_error(None, _text(text))
        return _show(request, found, form, status=422)
    except (TransitionRefused, DuplicateEntry) as exc:
        messages.error(request, _text(exc.reasons[0]) if exc.reasons else _("Not allowed."))
        return see_other(order_url)
    except OrderError:
        raise Http404 from None
    if created:
        messages.success(
            request,
            _("Return %(number)s requested. We will write to you by email.")
            % {"number": ret.number},
        )
    else:
        messages.info(request, _("This return was already requested."))
    return see_other(order_url)
