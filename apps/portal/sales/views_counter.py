"""Counter sale (plan-008 F12, A4): search variants, build a ticket, live server quote, one
non-PayPal payment of exactly the total.

Thin: `orders.services.counter` owns the price and the sale. The ticket is client state (hidden
`variant[]` / `qty[]` inputs); every change posts the whole ticket to `counter_quote` and gets the
server's quote back, so the screen never computes money. The sale POST carries a `sale_key` (a
uuid4 rendered on GET: a double tap or a replay returns the same sale) and `expected_total`
(what the screen showed: a different fresh quote answers 409 with the new quote and writes
nothing). An optional discount code (plan-011 K20, D9) is priced by the live quote and by the
sale with the same code and the same linked customer, so the totals agree; a code that does not
apply makes the sale a 409 with the reason and writes nothing.

plan-024: with "PayPal QR" the same POST holds the goods (`counter_paypal.hold_counter_sale`) and
opens the QR page (`views_counter_paypal`). The counter page lists the PayPal sales, warns this
staff member about an unfinished one of theirs, and `?from=<number>` fills the ticket with the
items of an expired or cancelled one.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from allauth.account.internal.flows.reauthentication import did_recently_reauthenticate
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import CharField, F, Value
from django.db.models.functions import Coalesce, NullIf
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import Role, User
from apps.accounts.permissions import require_role
from apps.accounts.selectors import search_customers
from apps.catalogue.models import Variant
from apps.marketing.identity import customer_for_user
from apps.marketing.messages import message_for
from apps.marketing.presenter import coupon_line
from apps.marketing.selectors import order_code_for_viewer
from apps.orders import pricing
from apps.orders.errors import (
    CouponRefused,
    OrderError,
    PermissionDeniedError,
    PriceChanged,
    QuoteRefused,
    ValidationFailed,
)
from apps.orders.models import MAX_LINE_UNITS, Channel, Order, OrderStatus, PaymentKind
from apps.orders.portal_selectors import counter_variants, waiting_counter_sales
from apps.orders.pricing import Quote, QuoteItem, QuoteLine
from apps.orders.services.counter import (
    CounterContact,
    CounterPayment,
    counter_quote,
    place_counter_sale,
    refusal_codes,
)
from apps.orders.services.counter_paypal import hold_counter_sale, waiting_sale_of
from apps.orders.services.ledger import StaffMethod
from apps.payments import selectors as payment_selectors
from apps.portal.dialogs import in_modal
from apps.portal.orders import ticket
from apps.portal.orders.present import customer_label, never_delivered
from apps.portal.orders.texts import method_label
from apps.portal.orders.views import see_other
from apps.portal.password_step import password_first
from apps.portal.reports.http import report_link
from apps.portal.stock.present import thumb_url
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES
from apps.stock.errors import StockError
from apps.stock.selectors import thumb_subquery
from apps.stock.selectors.stock import available_for

from .forms import (
    PAYPAL_QR,
    ContactFields,
    CounterSaleForm,
    CustomerPick,
    posted_coupon,
    posted_lines,
    private_page,
)

OWNER = Role.OWNER
MAX_QUERY = 100

# Why a line or the order cannot be sold, in words for the person at the counter.
LINE_ERRORS = {
    pricing.UNBUYABLE: gettext_lazy("This item cannot be sold."),
    pricing.BAD_QTY: gettext_lazy("Enter a quantity from 1 to 999."),
    pricing.LINE_QTY_CAP: gettext_lazy("Enter a quantity from 1 to 999."),
    pricing.DUPLICATE: gettext_lazy("This item is in the ticket twice."),
    pricing.SHORT_STOCK: gettext_lazy("Not enough stock."),
}
ORDER_ERRORS = {
    pricing.ORDER_UNITS_CAP: gettext_lazy("There are too many units in this sale."),
    pricing.EMPTY: gettext_lazy("Add at least one item."),
}


@dataclass(frozen=True)
class TicketPart:
    """One priced part of a ticket line: an offer part and/or a normal part (plan-010 A3)."""

    qty: int
    unit_price: Decimal
    line_total: Decimal
    on_offer: bool


@dataclass(frozen=True)
class TicketLine:
    variant_id: int
    qty: int
    name: str
    label: str
    sku: str
    available: int
    unit_price: Decimal | None
    line_total: Decimal | None
    error: str
    parts: tuple[TicketPart, ...] = ()  # more than one only for a split (offer part first)
    on_offer: bool = False
    thumb_url: str = ""


def _is_owner(request: HttpRequest) -> bool:
    return getattr(request.user, "role", "") == OWNER


class LinkNeedsPassword(Exception):
    """A customer was posted but the owner has not typed the password lately."""


def _can_link(request: HttpRequest) -> bool:
    """Linking a customer makes that customer Verified (S05), so it needs a fresh password:
    owner only, and re-authenticated within allauth's window."""
    return _is_owner(request) and did_recently_reauthenticate(request)


def _variant_text(ids: list[int]) -> dict[int, tuple[str, str, str, int, str]]:
    """(name, option label, SKU, free units, thumb URL) per variant id, in the active language."""
    english = (translation.get_language() or "it").startswith("en")
    rows = (
        Variant.objects.filter(pk__in=ids)
        .select_related("product", "value1", "value2")
        .annotate(
            thumb_path=Coalesce(
                NullIf(F("image__thumb"), Value("")),
                thumb_subquery("product_id"),
                output_field=CharField(),
            )
        )
    )
    free = available_for(ids)
    out: dict[int, tuple[str, str, str, int, str]] = {}
    for v in rows:
        name = (v.product.name_en if english else "") or v.product.name_it
        values = [v.value1, v.value2]
        label = " / ".join(
            ((x.value_en if english else "") or x.value_it) for x in values if x is not None
        )
        out[v.pk] = (name, label, v.sku, free.get(v.pk, 0), thumb_url(v.thumb_path))  # type: ignore[attr-defined]
    return out


def _ticket(items: list[QuoteItem], q: Quote) -> list[TicketLine]:
    texts = _variant_text([i.variant_id for i in items])
    by_variant: dict[int, list[QuoteLine]] = {}
    for qline in q.lines:  # a split gives two quote lines of one variant, offer part first
        by_variant.setdefault(qline.variant_id, []).append(qline)
    lines: list[TicketLine] = []
    for item in items:
        unknown = (_("Unknown item"), "", "", 0, "")
        name, label, sku, free, thumb = texts.get(item.variant_id, unknown)
        parts = by_variant.get(item.variant_id, [])
        ln = parts[0] if parts else None
        error = ""
        if ln is not None and ln.error:
            error = str(LINE_ERRORS.get(ln.error, _("This item cannot be sold.")))
        lines.append(
            TicketLine(
                variant_id=item.variant_id,
                qty=item.qty,
                name=name,
                label=label,
                sku=sku,
                available=free,
                unit_price=ln.unit_price if ln is not None and not ln.error else None,
                line_total=(
                    sum((p.line_total for p in parts), Decimal("0.00"))
                    if ln is not None and not ln.error
                    else None
                ),
                error=error,
                parts=(
                    tuple(TicketPart(p.qty, p.unit_price, p.line_total, p.on_offer) for p in parts)
                    if ln is not None and not ln.error
                    else ()
                ),
                on_offer=any(p.on_offer for p in parts) and not error,
                thumb_url=thumb,
            )
        )
    return lines


def _apply_op(items: list[QuoteItem], op: str, raw_variant: str) -> list[QuoteItem]:
    """add / inc / dec / rm on one variant; anything else leaves the ticket as it is."""
    try:
        target = int(raw_variant)
    except ValueError:
        return items
    qty = {i.variant_id: i.qty for i in items}
    if op in ("add", "inc"):
        qty[target] = min(999, qty.get(target, 0) + 1)
    elif op == "dec" and target in qty:
        qty[target] = max(1, qty[target] - 1)
    elif op == "rm":
        qty.pop(target, None)
    return [QuoteItem(v, n) for v, n in qty.items()]


def _picked_customer(request: HttpRequest) -> tuple[User | None, bool]:
    """The owner's linked customer from the posted `customer` id, and whether the id was fine.
    Staff may not link one (403)."""
    if not request.POST.get("customer"):
        return None, True
    if not _is_owner(request):
        raise PermissionDenied
    if not _can_link(request):
        raise LinkNeedsPassword
    pick = CustomerPick(request.POST)
    if not pick.is_valid():
        return None, False
    return pick.cleaned_data["customer"], True


def _ticket_context(
    request: HttpRequest,
    items: list[QuoteItem],
    *,
    customer: User | None,
    quote: Quote | None = None,
    malformed: bool = False,
    coupon_code: str = "",
) -> dict[str, Any]:
    if not items and quote is None:  # an empty ticket needs no price (no queries)
        return {
            "ticket": [],
            "total": Decimal("0.00"),
            "savings": Decimal("0.00"),
            "coupon_code": coupon_code,
            "coupon_discount": Decimal("0.00"),
            "coupon_line": None,
            "errors": [_("The ticket is not valid. Remove the item and add it again.")]
            if malformed
            else [],
            "sellable": False,
            "empty": True,
            "customer": customer,
            "is_owner": _is_owner(request),
            "can_link": _can_link(request),
        }
    q = quote or counter_quote(items, coupon_code=coupon_code, customer=customer_for_user(customer))
    codes = refusal_codes(q)
    errors = [str(ORDER_ERRORS[c]) for c in q.order_errors if c in ORDER_ERRORS] if items else []
    if malformed:
        errors.append(_("The ticket is not valid. Remove the item and add it again."))
    return {
        "ticket": _ticket(items, q),
        "total": q.total,
        "savings": q.savings,
        "coupon_code": coupon_code,
        "coupon_discount": q.coupon_discount,
        "coupon_line": coupon_line(
            q, lang=(translation.get_language() or "it")[:2], typed_code=coupon_code
        ),
        "errors": errors,
        "sellable": codes is None and not malformed,
        "empty": not items,
        "customer": customer,
        "is_owner": _is_owner(request),
        "can_link": _can_link(request),
    }


def _posted_contact(request: HttpRequest) -> dict[str, str]:
    return {
        "name": request.POST.get("contact_name", "")[:150],
        "phone": request.POST.get("contact_phone", "")[:30],
        "email": request.POST.get("contact_email", "")[:254],
    }


def done_url(number: str, *, modal: bool, replay: bool = False) -> str:
    """Where a finished counter sale is shown: its "Sale done" dialog on the counter page, or
    (`modal=False`) its own page."""
    if not modal:
        url = reverse("portal:counter_done", kwargs={"number": number})
        return url + "?replay=1" if replay else url
    return reverse("portal:counter_sale") + f"?done={number}" + ("&replay=1" if replay else "")


def _open_dialog(request: HttpRequest) -> str:
    """`?paypal=<number>` / `?done=<number>`: the counter page opens that sale's PayPal QR or its
    "Sale done" in its dialog as it loads (owner 2026-12-29). An odd number opens nothing; the
    dialog's own view checks the sale."""
    for key, name in (("paypal", "portal:counter_paypal"), ("done", "portal:counter_done")):
        number = request.GET.get(key, "")[:40]
        if not number:
            continue
        try:
            url = reverse(name, kwargs={"number": number})
        except NoReverseMatch:
            return ""
        replay = key == "done" and request.GET.get("replay") == "1"
        return url + "?modal=1" + ("&replay=1" if replay else "")
    return ""


def staff_methods() -> list[tuple[str, str]]:
    return [
        (StaffMethod.CASH.value, _("Cash")),
        (StaffMethod.CARD_TERMINAL.value, _("Card terminal")),
        (StaffMethod.BANK_TRANSFER.value, _("Bank transfer")),
    ]


def _sale_context(request: HttpRequest, ticket: dict[str, Any], key: Any) -> dict[str, Any]:
    paypal = payment_selectors.paypal_ready()
    return {
        **ticket,
        "sale_key": key,
        "methods": staff_methods() + ([(PAYPAL_QR, _("PayPal QR"))] if paypal else []),
        "paypal": paypal,
        "strip": waiting_counter_sales(),
        "waiting_sale": waiting_sale_of(request.user),  # type: ignore[arg-type]
        "other_customer": bool(request.POST.get("other_customer")),
        "coupon_value": ticket.get("coupon_code", ""),
        "method": request.POST.get("method", StaffMethod.CASH.value),
        "reference": request.POST.get("reference", ""),
        "contact": _posted_contact(request),
        "reauth_url": reverse("account_reauthenticate")
        + "?"
        + urlencode({"next": reverse("portal:counter_sale")}),
    }


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
@private_page
def counter_sale(request: HttpRequest) -> HttpResponse:
    if request.method == "GET":
        items, code = _start_again(request)
        ticket = _ticket_context(request, items, customer=None, coupon_code=code)
        context = {**_sale_context(request, ticket, uuid4()), "open_dialog": _open_dialog(request)}
        return render(request, "portal/counter/sale.html", context)
    return _complete_sale(request)


def _start_again(request: HttpRequest) -> tuple[list[QuoteItem], str]:
    """`?from=<number>`: the items and code of an expired or cancelled PayPal sale, priced fresh.
    The customer is never copied; a code this person may not see is left out."""
    number = request.GET.get("from", "")[:40]
    if not number:
        return [], ""
    order = Order.objects.filter(
        number=number,
        channel=Channel.STORE,
        payment_option="A",
        status__in=(OrderStatus.EXPIRED, OrderStatus.CANCELLED),
    ).first()
    if order is None:
        return [], ""
    merged: dict[int, int] = {}
    for variant_id, qty in order.lines.order_by("pk").values_list("variant_id", "qty"):
        merged[variant_id] = min(MAX_LINE_UNITS, merged.get(variant_id, 0) + qty)
    code = order.coupon_code
    if code and order_code_for_viewer(code, owner=_is_owner(request)) != code:
        code = ""
    return [QuoteItem(v, q) for v, q in merged.items()], code


def _complete_sale(request: HttpRequest) -> HttpResponse:
    items, shape_ok = posted_lines(request.POST)
    needs_password = False
    try:
        customer, customer_ok = _picked_customer(request)
    except LinkNeedsPassword:
        customer, customer_ok, needs_password = None, True, True
    # a forged "paypal" without configuration is just an unknown choice: nothing is created
    paypal = request.POST.get("method") == PAYPAL_QR and payment_selectors.paypal_ready()
    form = CounterSaleForm(request.POST, paypal=paypal)
    key = form.cleaned_data["sale_key"] if form.is_valid() else uuid4()
    code = posted_coupon(request.POST)

    def again(status: int, **extra: Any) -> HttpResponse:
        ticket = _ticket_context(request, items, customer=customer, coupon_code=code, **extra)
        return render(
            request, "portal/counter/sale.html", _sale_context(request, ticket, key), status=status
        )

    if needs_password:  # nothing is recorded and no POST is kept for a later replay
        messages.error(request, _("Linking a customer needs your password. Link it again."))
        return again(422)
    if not form.is_valid() or not shape_ok or not items or not customer_ok:
        if not customer_ok:
            messages.error(request, _("Choose an active customer account."))
        for texts in form.errors.values():
            for text in texts:
                messages.error(request, str(text))
        if not items:
            messages.error(request, _("Add at least one item."))
        return again(422, malformed=not shape_ok)
    data = form.cleaned_data
    typed = ContactFields(request.POST)
    if not typed.is_valid():
        messages.error(request, _("The customer details are too long."))
        return again(422)
    contact = CounterContact(
        name=typed.cleaned_data["contact_name"],
        phone=typed.cleaned_data["contact_phone"],
        email=typed.cleaned_data["contact_email"],
    )
    sale_args: dict[str, Any] = {
        "actor": request.user,
        "customer": customer,
        "contact": contact,
        "coupon_code": code,
        "sale_key": str(key),
        "expected_total": data["expected_total"],
        "other_customer": data["other_customer"],
    }
    try:
        if data["method"] == PAYPAL_QR:
            sale = hold_counter_sale(items, **sale_args)
        else:
            payment = CounterPayment(data["method"], data["reference"])
            sale = place_counter_sale(items, payment, **sale_args)
    except PriceChanged as exc:
        messages.error(
            request, _("The price changed. Check the new total, then complete the sale.")
        )
        return again(409, quote=exc.extra.get("quote"))
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except CouponRefused as exc:  # before OrderError: say why the code was refused
        messages.error(request, message_for(exc.code or "invalid"))
        return again(409)
    except QuoteRefused:
        messages.error(request, _("These items cannot be sold."))
        return again(422)
    except ValidationFailed as exc:
        for texts in exc.errors.values():
            for text in texts:
                messages.error(request, translate(text))
        return again(422)
    except StockError as exc:
        messages.error(request, _stock_text(exc, items))
        return again(409)
    except OrderError as exc:
        messages.error(request, translate(exc.reasons[0]) if exc.reasons else _("Not allowed now."))
        return again(409)
    # with JavaScript the counter page stays and opens the PayPal QR or "Sale done" in its dialog
    modal = bool(getattr(request, "htmx_boosted", False))  # set by HtmxBoostMiddleware
    number = sale.order.number
    if never_delivered(sale.order):  # a PayPal sale: its QR shows where it stands
        if data["method"] != PAYPAL_QR:  # a replay with other money: say nothing was taken
            messages.warning(request, _not_recorded(sale.order))
        if modal:
            return see_other(reverse("portal:counter_sale") + f"?paypal={number}")
        return see_other(reverse("portal:counter_paypal", kwargs={"number": number}))
    # sale.replayed: the sale key already made a sale (maybe with another ticket): say so
    return see_other(done_url(number, modal=modal, replay=sale.replayed))


def _not_recorded(order: Order) -> str:
    """The sale key belongs to a PayPal sale whose goods were not given."""
    if order.status != OrderStatus.NEW:
        return _(
            "This sale was already started with PayPal. No cash or card was recorded. "
            "Start a new sale."
        )
    if order.needs_review:
        return _(
            "This sale was already started with PayPal. No cash or card was recorded. "
            "The owner must check this sale."
        )
    return _(
        "This sale was already started with PayPal. No cash or card was recorded. "
        "To take cash, card or bank transfer, use the buttons on this page."
    )


def _stock_text(exc: StockError, items: list[QuoteItem]) -> str:
    variant_id = getattr(exc, "variant_id", None)
    available = getattr(exc, "available", None)
    if variant_id is None or available is None:
        return _("Not enough stock. Check the quantities.")
    name = _variant_text([variant_id]).get(variant_id, ("", "", "", 0))[0]
    return _("Not enough stock: only %(n)d left of %(name)s.") % {"n": available, "name": name}


@require_role(*PORTAL_ROLES)
@require_GET
@private_page
def counter_find(request: HttpRequest) -> HttpResponse:
    q = request.GET.get("q", "").strip()[:MAX_QUERY]
    english = (translation.get_language() or "it").startswith("en")
    found = counter_variants(q) if q else []
    return render(
        request,
        "portal/counter/_find.html",
        {
            "q": q,
            "found": [{"v": v, "thumb_url": thumb_url(v.thumb)} for v in found],
            "english": english,
        },
    )


@require_role(*PORTAL_ROLES)
@require_POST
@private_page
def counter_quote_view(request: HttpRequest) -> HttpResponse:
    """The ticket after one change (`op` + `v`) with the server quote: 200, or 422 when a line
    or the order cannot be sold (the partial shows why)."""
    items, shape_ok = posted_lines(request.POST)
    items = _apply_op(items, request.POST.get("op", ""), request.POST.get("v", ""))
    needs_password = False
    try:
        customer, _ok = (
            (None, True)
            if request.POST.get("op") == "clear_customer"
            else _picked_customer(request)
        )
    except LinkNeedsPassword:
        customer, needs_password = None, True
    ctx = _ticket_context(
        request,
        items,
        customer=customer,
        malformed=not shape_ok,
        coupon_code=posted_coupon(request.POST),
    )
    status = 200 if (ctx["sellable"] or ctx["empty"]) and shape_ok and not needs_password else 422
    if needs_password:
        ctx["errors"] = [
            *ctx["errors"],
            _("Linking a customer needs your password. Link it again."),
        ]
    response = render(
        request,
        "portal/counter/_quote.html",
        {**ctx, "oob": True, "contact": _posted_contact(request)},
        status=status,
    )
    if request.POST.get("from_dialog"):  # a customer or code chosen in the dialog: close it
        response["HX-Trigger"] = "peModalClose"
    return response


def _extras(request: HttpRequest) -> HttpResponse:
    """The Customer and discount dialog (owner 2026-12-29): the owner links a customer account
    there (the search needs a fresh password), everyone types a discount code. A direct load goes
    back to the sale."""
    if not in_modal(request):
        return see_other(reverse("portal:counter_sale"))
    context = {
        "is_owner": _is_owner(request),
        "can_link": _can_link(request),
        "coupon_value": request.GET.get("coupon_code", "")[:40],
    }
    return render(request, "portal/counter/_extras_modal.html", context)


@require_role(*PORTAL_ROLES)
@require_GET
@private_page
def counter_extras(request: HttpRequest) -> HttpResponse:
    return _extras(request)


@require_role(OWNER)
@require_http_methods(["GET", "POST"])  # POST: the password typed in the dialog
@private_page
@password_first
def counter_extras_link(request: HttpRequest) -> HttpResponse:
    """The same dialog after the password: the customer search is open (S05). It only reads, so
    a POST that reaches it (the password already fresh) just shows the dialog again."""
    return _extras(request)


@require_role(OWNER)
@require_GET
@private_page
def counter_customers(request: HttpRequest) -> HttpResponse:
    if not _can_link(request):  # the customer list is only for a fresh password (S05)
        raise PermissionDenied
    q = request.GET.get("q", "").strip()[:MAX_QUERY]
    return render(request, "portal/counter/_customers.html", {"q": q, "found": search_customers(q)})


@require_role(*PORTAL_ROLES)
@require_GET
@private_page
def counter_done(request: HttpRequest, number: str) -> HttpResponse:
    order = Order.objects.select_related("user").filter(number=number, channel="store").first()
    if order is None:
        raise Http404
    if never_delivered(order):  # never "Sale done" for goods that are only held
        url = reverse("portal:counter_paypal", kwargs={"number": order.number})
        return see_other(url + "?modal=1" if in_modal(request) else url)
    first_method = (
        order.payments.filter(kind=PaymentKind.PAYMENT)
        .order_by("pk")
        .values_list("method", flat=True)
        .first()
    )
    template = "_done_modal.html" if in_modal(request) else "done.html"
    return render(
        request,
        f"portal/counter/{template}",
        {
            "order": order,
            "receipt_report": report_link(
                kind=_("Receipt"),
                ref=order.number,
                name="order_receipt",
                kwargs={"number": order.number},
            ),
            "ticket_report": ticket.ticket_report(order.number),
            "replay": request.GET.get("replay") == "1",
            "method_label": method_label(first_method) if first_method else "",
            "paid_by_paypal": first_method == PAYPAL_QR,
            "customer_name": customer_label(order),
        },
    )
