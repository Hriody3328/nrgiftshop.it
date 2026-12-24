"""Orders list, order detail, packing slip and receipt (plan-008 F02, F03, F13). Thin: parse the
query, call the selectors, shape the data with `present`, render. Every button on the detail page
comes from `apps.orders.actions.available_actions`; the writes live in `views_actions` and
`views_owner`, and the services decide whether they are allowed."""

from dataclasses import replace
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseRedirect,
)
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core.middleware import keep_session_expiry
from apps.core.privacy import ERASED_DOMAIN
from apps.fulfilment.carriers import CARRIERS
from apps.fulfilment.selectors import (
    carrier_delivered_ids,
    labels_available,
    live_shipment,
    tracking_info,
)
from apps.fulfilment.services.labels import default_weight_g
from apps.marketing import selectors as marketing_selectors
from apps.orders import customer_selectors
from apps.orders import portal_selectors as ps
from apps.orders.errors import OrderError, PermissionDeniedError, ValidationFailed
from apps.orders.models import Order
from apps.orders.selectors import staff_order_view
from apps.portal import services as portal_services
from apps.portal.services import InvalidPreferenceError
from apps.portal.stock.pager import numbered_pager, paginate
from apps.portal.stock.texts import translate
from apps.portal.views import PORTAL_ROLES

from . import present, texts
from . import selectors as list_selectors
from . import tax_free as tax_free_present
from .forms import CARRIER_DELIVERED, ListQuery

DUE = "due"  # the "Payment due" filter, which the "To collect" card turns on
FILTER_LABELS = (
    ("to_confirm", gettext_lazy("To confirm")),
    ("bc_new", gettext_lazy("Waiting for manual confirm")),
    ("waiting_payment", gettext_lazy("Waiting for payment")),
    ("ready_pickup", gettext_lazy("Ready for pickup")),
    (DUE, gettext_lazy("Payment due")),
    ("needs_review", gettext_lazy("Needs review")),
    ("cancel_requested", gettext_lazy("Cancel requested")),
    (CARRIER_DELIVERED, gettext_lazy("Carrier delivered")),
)
TAB_LABELS = (
    ("all", gettext_lazy("All")),
    ("new", gettext_lazy("New")),
    ("confirmed", gettext_lazy("Confirmed")),
    ("shipped", gettext_lazy("Shipped")),
)
CHANNEL_SEGMENTS = (
    ("", gettext_lazy("All")),
    ("online", gettext_lazy("Online")),
    ("store", gettext_lazy("Counter")),
)


# --- shared helpers (also used by views_actions and views_owner) -------------------------------
def _can_send_sorry(order: Any) -> bool:
    """Mirror of `send_sorry_coupon`: a live account, or an order email that is not erased."""
    user = order.user if order.user_id is not None else None
    if user is not None and user.is_active and user.erased_at is None:
        return True
    email = (order.email or "").strip().lower()
    return bool(email) and not email.endswith(ERASED_DOMAIN)


def protect(response: HttpResponse, *, form: bool = True) -> HttpResponse:
    """Customer data: never cached (S09). A page with a POST form also sends `same-origin`
    (never `no-referrer`: browsers would post `Origin: null` and CSRF would answer 403)."""
    patch_cache_control(response, no_store=True, private=True)
    if form:
        response["Referrer-Policy"] = "same-origin"
    return response


def safe_next(request: HttpRequest, fallback: str) -> str:
    """The posted `next` when it is a portal path of this site, else `fallback`."""
    target = request.POST.get("next", "")
    if (
        target.startswith("/portal/")
        and not target.startswith("//")
        and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        )
    ):
        return target
    return fallback


def see_other(url: str) -> HttpResponseRedirect:
    """Post / redirect / get: every write answers 303 (S03)."""
    return HttpResponseRedirect(url, status=303)


def detail_url(number: str, anchor: str = "") -> str:
    url = reverse("portal:order_detail", kwargs={"number": number})
    return f"{url}#{anchor}" if anchor else url


def order_id_of(number: str) -> int:
    order_id = Order.objects.filter(number=number).values_list("pk", flat=True).first()
    if order_id is None:
        raise Http404("No such order")
    return int(order_id)


def fail(request: HttpRequest, exc: OrderError) -> None:
    """Show a service refusal as a message. A permission error is a 403, never a message."""
    if isinstance(exc, PermissionDeniedError):
        raise PermissionDenied
    if isinstance(exc, ValidationFailed) and exc.errors:
        for items in exc.errors.values():
            for text in items:
                messages.error(request, translate(text))
        return
    messages.error(request, translate(exc.reasons[0]) if exc.reasons else _("Not allowed now."))


# --- the list ----------------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_GET
def orders_list(request: HttpRequest) -> HttpResponse:
    user = present.current_user(request)
    query = ListQuery.from_get(request.GET)
    delivered = carrier_delivered_ids() if query.carrier_delivered else None

    def listed(tab: str) -> Any:
        qs = ps.order_list(
            tab=tab,
            filters=query.core_filters,
            method=query.method,
            channel=query.channel,
            pay_method=query.pm,
            tax_free=query.tf,
            q=query.q,
        )
        return qs if delivered is None else qs.filter(pk__in=delivered)

    # a back / forward restore asks for the whole page: the rows alone would be cached as it
    restoring = request.headers.get("HX-History-Restore-Request") == "true"
    partial = bool(request.headers.get("HX-Request")) and not restoring
    # the badge on the Online segment. Only the Online tab that lists every online order (tab
    # All, no filter, no search) clears it, before the rows are read, so an order that arrives in
    # between is listed rather than lost; a filtered Online view could hide the orders it counted.
    # Accepted gap: an order whose checkout commits after this mark but was created before it is
    # never counted (it is on the next list load). The search partial has no segments.
    new_online = 0
    if not partial:
        if _lists_every_online_order(query):
            portal_services.mark_online_seen(user)
        else:
            new_online = _new_online_count(user)
    qs = listed(query.tab)
    # the cards' numbers (status counts and values, money to collect) for the same search and
    # filters, in one query; the search's partial answer has only the rows, so it skips them
    summary = None
    counter = None
    if not partial and query.is_store:
        # cards over the channel + search, never the `pm` filter (see `counter_summary`)
        counter = list_selectors.counter_summary(
            ps.order_list(channel=query.channel, q=query.q), today=timezone.localdate()
        )
    elif not partial:
        summary = list_selectors.list_summary(listed("all"))
    page, per_page = paginate(user, qs, "orders", query.page)
    rows = [present.list_row(o) for o in page.object_list]
    list_url = reverse("portal:orders")

    def link(number: int | None) -> str:
        return query.url(list_url, page=str(number) if number else None)

    pager = numbered_pager(
        page, link, key="orders", per_page=per_page, next_url=query.url(list_url)
    )
    # the phones' scroll window (stock/_more.html, catalogue.js) appends "&page=N", so its base
    # URL always carries a "?"
    if "?" not in pager["page_url"]:
        pager["page_url"] += "?"
    context: dict[str, Any] = {
        "rows": rows,
        "pager": pager,
        "deliver_in_rows": query.carrier_delivered,
        "return_url": query.url(list_url, page=query.page),
        "query": query,
        "list_url": list_url,
        "segments": _segments(query, list_url, new_online=new_online),
        "new_online": new_online,
        "counter_cards": _counter_cards(query, counter, list_url),
        "tabs": []
        if query.is_store
        else [
            {
                "key": key,
                "label": label,
                "url": query.url(list_url, tab=key),
                "on": query.tab == key,
                "count": summary.counts[key] if summary else None,
                "amount": summary.amounts[key] if summary else None,
            }
            for key, label in TAB_LABELS
        ],
        "collect": _collect_card(query, summary, list_url),
        "filter_options": [(k, label, k in query.filters) for k, label in FILTER_LABELS],
        "method_options": [(m, texts.delivery_label(m), m == query.method) for m in ps.METHODS],
        "pay_options": [(m, texts.method_label(m), m == query.pm) for m in ps.PAY_METHODS],
        "filters_on": bool(query.filters or query.method or query.pm or query.tf),
        "per_page_url": reverse("portal:orders_per_page_pref"),
        "tf_csv": _tax_free_csv_links(user) if query.is_store else [],
    }
    response = render(
        request, "portal/orders/_rows.html" if partial else "portal/orders/list.html", context
    )
    patch_vary_headers(response, ("HX-Request",))
    return protect(response)


def _lists_every_online_order(query: ListQuery) -> bool:
    """The view shows exactly what the badge counts: the Online channel, tab All, no filter."""
    return query.channel == "online" and query.tab == "all" and not query.has_filters


def _new_online_count(user: Any) -> int:
    return ps.new_online_count(portal_services.ensure_online_seen_since(user))


@keep_session_expiry
@require_GET
def orders_online_badge(request: HttpRequest) -> HttpResponse:
    """The Online segment's badge, polled by the page. No `require_role`: its redirect to the
    login page would be followed by the XHR and swapped into the badge. Anyone who is not staff
    or owner (also after the session expired) gets an empty 286, which clears the badge and
    stops htmx's polling."""
    user: Any = request.user
    if not (user.is_active and getattr(user, "role", None) in PORTAL_ROLES):
        return protect(HttpResponse(status=286), form=False)
    body = render_to_string("portal/orders/_online_badge.html", {"count": _new_online_count(user)})
    return protect(HttpResponse(body), form=False)


def _tax_free_csv_links(user: Any) -> list[tuple[str, str]]:
    """The owner's Tax Free CSV downloads (this and last month); staff get none."""
    if getattr(user, "role", "") != Role.OWNER:
        return []
    url = reverse("portal:tax_free_csv")
    return [
        (label, f"{url}?month={value}")
        for label, value in tax_free_present.month_links(timezone.localdate())
    ]


def _segments(query: ListQuery, list_url: str, *, new_online: int = 0) -> list[dict[str, Any]]:
    """All / Online / Counter, a plain link each (D0011). Search and filters travel between All
    and Online; Counter keeps the search only (a sale has no online filters), and leaving Counter
    drops its payment-method filter. While the badge counts new online orders, Online opens the
    plain Online list, which shows them all and clears the badge."""
    out = []
    for key, label in CHANNEL_SEGMENTS:
        if key == "store":
            target = ListQuery(channel="store", q=query.q)
        elif key == "online" and new_online:
            target = ListQuery(channel="online")
        else:
            target = replace(query, channel=key, pm="", page="")
            if query.is_store:
                target = ListQuery(channel=key, q=query.q)
        out.append(
            {
                "key": key or "all",
                "label": label,
                "url": target.url(list_url),
                "on": key == query.channel,
            }
        )
    return out


def _counter_cards(
    query: ListQuery, summary: list_selectors.CounterSummary | None, list_url: str
) -> list[dict[str, Any]]:
    """The Counter tab's four cards. Cash and Card toggle the `pm` filter; Today / This month are
    figures only. Empty on other tabs and on the search's partial answer."""
    if summary is None or not query.is_store:
        return []

    def toggle(method: str) -> str:
        return replace(query, pm="" if query.pm == method else method, page="").url(list_url)

    return [
        {
            "key": "today",
            "label": _("Today"),
            "icon": "clock",
            "count": summary.today_count,
            "amount": summary.today_amount,
        },
        {
            "key": "month",
            "label": _("This month"),
            "icon": "layers",
            "count": summary.month_count,
            "amount": summary.month_amount,
        },
        {
            "key": "cash",
            "label": _("Cash"),
            "icon": "cash",
            "amount": summary.cash_amount,
            "url": toggle("cash"),
            "on": query.pm == "cash",
        },
        {
            "key": "card",
            "label": _("Card"),
            "icon": "card",
            "amount": summary.card_amount,
            "url": toggle("card_terminal"),
            "on": query.pm == "card_terminal",
        },
    ]


def _collect_card(
    query: ListQuery, summary: list_selectors.ListSummary | None, list_url: str
) -> dict[str, Any] | None:
    """The "To collect" card: the money still owed on the listed orders. A tap turns the list's
    "Payment due" filter on (on the All tab: due orders are Confirmed, Shipped or Ready), a second
    tap turns it off again. None on the search's partial answer (no cards there)."""
    if summary is None:
        return None
    on = DUE in query.filters
    if on:
        url = replace(query, filters=tuple(f for f in query.filters if f != DUE)).url(list_url)
    else:
        url = replace(query, filters=(*query.filters, DUE)).url(list_url, tab=None)
    return {
        "count": summary.collect_count,
        "amount": summary.collect_amount,
        "url": url,
        "on": on,
    }


@require_role(*PORTAL_ROLES)
@require_POST
def orders_per_page_pref(request: HttpRequest) -> HttpResponse:
    """Remember the rows per page of the orders list; back to the list (page 1)."""
    try:
        portal_services.set_preference(
            present.current_user(request), "orders.per_page", request.POST.get("per_page", "")
        )
    except InvalidPreferenceError:
        return HttpResponseBadRequest("Unknown page size.")
    return see_other(safe_next(request, reverse("portal:orders")))


# --- the detail --------------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_GET
def order_detail(request: HttpRequest, number: str) -> HttpResponse:
    order_id = order_id_of(number)
    page = ps.order_page(order_id)
    if page is None:
        raise Http404("No such order")
    shipment = live_shipment(order_id)
    tracking = tracking_info(shipment) if shipment is not None else None
    user = present.current_user(request)
    role = present.role_of(request)
    context = present.detail_context(
        page, role=role, viewer=user, shipment=shipment, tracking=tracking
    )
    label_create = (
        shipment is None and "ship" in context["actions"] and labels_available(page.order)
    )
    context.update(present.label_context(number, shipment, tracking, label_create=label_create))
    if label_create:
        context["default_weight_g"] = default_weight_g(page.order)
    context.update(
        {
            "act_url": reverse("portal:order_act", kwargs={"number": number}),
            "list_url": reverse("portal:orders"),
            "slip_url": reverse("portal:order_slip", kwargs={"number": number}),
            "receipt_url": reverse("portal:order_receipt", kwargs={"number": number}),
            "collect_url": reverse("portal:payments_collect", kwargs={"number": number}),
            "carriers": [(code, info.name) for code, info in CARRIERS.items()],
            "collect_methods": [(m, texts.method_label(m)) for m in texts.COLLECT_METHODS],
            "shipment_id": shipment.pk if shipment is not None else 0,
            "owner": None,
            "money_url": "",
            "coupon_code_shown": marketing_selectors.order_code_for_viewer(
                page.order.coupon_code, owner=role == Role.OWNER
            ),
        }
    )
    if context["store"]:
        context["tax_free"] = tax_free_present.card(page.order, page.bal, owner=role == Role.OWNER)
    if role == Role.OWNER:
        # Owner branch only: cost and profit never reach a staff page (S02).
        from apps.orders import owner_selectors

        context["owner"] = present.owner_block(
            owner_selectors.owner_costs(order_id), context["lines"]
        )
        context["activity"] = present.activity_block(owner_selectors.order_activity(order_id))
        context["money_url"] = reverse("portal:payments_order", kwargs={"number": number})
        context["sorry_ok"] = _can_send_sorry(page.order)
        context["owner_actions"] = [
            {
                **a,
                "url": reverse(
                    "portal:order_owner_action", kwargs={"number": number, "action": a["slug"]}
                ),
            }
            for a in context["owner_actions"]
        ]
    return protect(render(request, "portal/orders/detail.html", context))


# --- print pages -------------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_GET
def order_slip(request: HttpRequest, number: str) -> HttpResponse:
    """Packing slip: what to put in the box. No prices; gift notes in their own box."""
    view = staff_order_view(order_id_of(number))
    if view is None:
        raise Http404("No such order")
    order = view.order
    context = {
        "order": order,
        "lines": [
            {
                "name": present.pick(r["product_name_it"], r.get("product_name_en") or ""),
                "variant": present.pick(
                    r["variant_label_it"] or "", r.get("variant_label_en") or ""
                ),
                "sku": r["sku"],
                "qty": r["qty"],
                "gift_wrap": r["gift_wrap"],
                "gift_note": r["gift_note"],
            }
            for r in view.lines
        ],
        "customer": present.customer_card(
            order, Order.objects.select_related("user").get(pk=order["id"])
        ),
        "delivery_label": texts.delivery_label(order["delivery_method"] or ""),
        "back_url": detail_url(number),
    }
    return protect(render(request, "portal/orders/slip.html", context), form=False)


@require_role(*PORTAL_ROLES)
@require_GET
def order_receipt(request: HttpRequest, number: str) -> HttpResponse:
    """A printable "documento non fiscale" for any order."""
    order = Order.objects.filter(number=number).first()
    if order is None:
        raise Http404("No such order")
    receipt = customer_selectors.receipt_view(order)
    receipt["coupon_code"] = marketing_selectors.order_code_for_viewer(
        receipt["coupon_code"], owner=present.is_owner(request)
    )
    for row in receipt["payments"]:
        row["method_label"] = texts.method_label(row["method"])
        row["kind_label"] = texts.kind_label(row["kind"])
    context = {"r": receipt, "back_url": detail_url(number)}
    return protect(render(request, "portal/orders/receipt.html", context), form=False)
