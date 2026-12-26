"""Today's deliveries (plan-008 F11, A4): open Express orders on a route, with the day's actions.

Thin: the read model is `orders.portal_selectors.deliveries()`; every button comes from
`orders.actions.available_actions` (the same function the order detail uses); the buttons post to
the order action endpoint, which calls the services. Only the bulk "Out for delivery" is handled
here, one transaction per order (`ship_order`), so a refused order never blocks the others.
"""

import re
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import require_role
from apps.fulfilment.services import shipping
from apps.orders import actions
from apps.orders.errors import OrderError
from apps.orders.models import Order, OrderStatus
from apps.orders.portal_selectors import DeliveryRow, deliveries
from apps.orders.selectors import cancel_request_is_open
from apps.portal.orders.views import see_other
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from .forms import MAX_BULK_ORDERS, private_page

MAX_ROUTE_STOPS = 10  # Google Maps directions take an origin, up to 8 waypoints and a destination
# the page's filter cards: (show, label, icon); "" is All. Each card counts the stops it shows.
DELIVERY_CHIPS = (
    ("", gettext_lazy("All"), "layers"),
    ("todo", gettext_lazy("To take out"), "stock"),
    ("out", gettext_lazy("Out for delivery"), "truck"),
    ("due", gettext_lazy("To collect"), "cash"),
)


def address_line(order: Order) -> str:
    town = " ".join(p for p in (order.addr_cap, order.addr_city, order.addr_province) if p)
    return ", ".join(p for p in (order.addr_street, town) if p)


def phone_digits(phone: str) -> str:
    """International digits for a WhatsApp link: `+39 333...` and `0039...` keep their country,
    a bare Italian number gets 39."""
    raw = (phone or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return ""
    if raw.startswith("+"):
        return digits
    if digits.startswith("00"):
        return digits[2:]
    return digits if digits.startswith("39") and len(digits) > 10 else f"39{digits}"


def route_url(rows: list[DeliveryRow]) -> str:
    """Google Maps directions through the first stops, in route order (empty when none)."""
    stops = [address_line(r.order) for r in rows if address_line(r.order)][:MAX_ROUTE_STOPS]
    if not stops:
        return ""
    params = {"api": "1", "destination": stops[-1], "travelmode": "driving"}
    if len(stops) > 1:
        params["waypoints"] = "|".join(stops[:-1])
    return "https://www.google.com/maps/dir/?" + urlencode(params, quote_via=quote)


@dataclass(frozen=True)
class Card:
    """One stop. The flags are `available_actions` results, never decided here."""

    row: DeliveryRow
    address: str
    map_url: str
    tel: str
    whatsapp: str
    out: bool  # Confirmed: can go out for delivery (bulk checkbox)
    collect: bool
    deliver: bool
    refuse: bool
    out_for_delivery: bool  # already Shipped
    request_open: bool  # the customer asked to cancel (Q11): warn, and no bulk "out"

    @property
    def bulk_ok(self) -> bool:
        return self.out and not self.request_open

    @property
    def due(self) -> bool:
        return self.row.bal.balance > 0

    def shown_by(self, show: str) -> bool:
        """Whether the filter card `show` lists this stop ("" lists every stop)."""
        return {
            "todo": not self.out_for_delivery,
            "out": self.out_for_delivery,
            "due": self.due,
        }.get(show, True)


def build_card(row: DeliveryRow, *, role: str, viewer: object) -> Card:
    state = row.state(role=role, viewer=viewer)
    allowed = actions.available_actions(state)
    order = row.order
    address = address_line(order)
    phone = order.addr_phone or order.phone
    return Card(
        row=row,
        address=address,
        map_url="https://www.google.com/maps/search/?"
        + urlencode({"api": "1", "query": address}, quote_via=quote)
        if address
        else "",
        tel=re.sub(r"[^\d+]", "", phone),
        whatsapp=phone_digits(phone),
        out=actions.SHIP in allowed,
        collect=actions.COLLECT in allowed,
        deliver=actions.DELIVER in allowed,
        refuse=actions.REFUSE in allowed,
        out_for_delivery=order.status == OrderStatus.SHIPPED,
        request_open=state.request_open,
    )


@require_role(*PORTAL_ROLES)
@require_GET
@private_page
def deliveries_page(request: HttpRequest) -> HttpResponse:
    role = request.user.role  # type: ignore[union-attr]
    rows = deliveries()
    every = [build_card(r, role=role, viewer=request.user) for r in rows]
    show = request.GET.get("show", "")
    if show not in {value for value, _label, _icon in DELIVERY_CHIPS}:
        show = ""
    cards = [c for c in every if c.shown_by(show)]
    here = reverse("portal:deliveries")
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": sum(1 for c in every if c.shown_by(value)),
            "url": f"{here}?{urlencode({'show': value})}" if value else here,
            "on": show == value,
        }
        for value, label, icon in DELIVERY_CHIPS
    ]
    return render(
        request,
        "portal/deliveries/list.html",
        {
            "cards": cards,
            "total": len(every),
            "chips": chips,
            "show": show,
            "route_url": route_url([c.row for c in cards]),
            "out_count": sum(1 for c in cards if c.bulk_ok),
            "here": f"{here}?{urlencode({'show': show})}" if show else here,
            "list_url": here,
        },
    )


@require_role(*PORTAL_ROLES)
@require_POST
def deliveries_out(request: HttpRequest) -> HttpResponse:
    """Bulk "Out for delivery": each order is its own transaction ("n done, m refused")."""
    numbers = request.POST.getlist("order[]")[:MAX_BULK_ORDERS]
    wanted = Order.objects.filter(number__in=numbers, delivery_method="express")
    done = 0
    refused: list[str] = []
    for order in wanted.order_by("addr_cap", "addr_street", "id"):
        if cancel_request_is_open(order):  # Q11: the owner decides first; say so
            refused.append(_("%(n)s: the customer asked to cancel.") % {"n": order.number})
            continue
        try:
            shipping.ship_order(order.pk, actor=request.user)  # type: ignore[arg-type]
        except OrderError as exc:
            why = translate(exc.reasons[0]) if exc.reasons else _("Not allowed now.")
            refused.append(_("%(n)s: %(why)s") % {"n": order.number, "why": why})
        else:
            done += 1
    if not numbers:
        messages.error(request, _("Choose at least one order."))
    elif refused:
        messages.warning(
            request,
            _("%(done)d done, %(refused)d refused.") % {"done": done, "refused": len(refused)},
        )
        for text in refused:  # one line per order, each naming it
            messages.error(request, text)
    else:
        messages.success(
            request, _("%(done)d done, %(refused)d refused.") % {"done": done, "refused": 0}
        )
    return see_other(reverse("portal:deliveries"))
