"""Checkout (plan-005 Build B4): the page, the HTMX quote, the placing POST and the done page.

Thin by design (D0008): the form checks shape, `submit_checkout` owns every rule, this module maps
exceptions to status codes. Rate limits are hit here, before any transaction. There is NO path in
this module (or the storefront) that pays or confirms an order: A / B orders wait for plan-006.
"""

from dataclasses import dataclass
from typing import Any

from allauth.core.internal.httpkit import get_client_ip
from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.middleware.csp import get_nonce
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import get_language, gettext
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.customer_services import ADDRESS_LIMIT, save_checkout_address
from apps.accounts.models import User
from apps.accounts.selectors import (
    AddressSnapshot,
    address_snapshot,
    addresses_of,
    customer_level,
    profile_status,
)
from apps.audit.context import ip_key as make_ip_key
from apps.content.legal import LegalCodes, accepted_current
from apps.core import ratelimit
from apps.marketing import messages as coupon_messages
from apps.marketing import rules as coupon_rules
from apps.marketing import session as coupon_session
from apps.marketing.presenter import CouponLine
from apps.orders import gate, tokens
from apps.orders.cart import checkout_keys
from apps.orders.cart import services as cart_services
from apps.orders.cart import session as cart_session
from apps.orders.cart.selectors import CartView, cart_view, current_cart
from apps.orders.errors import (
    CheckoutKeyUsed,
    CouponRefused,
    LimitReached,
    OfferChanged,
    OptionNotAllowed,
    PriceChanged,
    QuoteRefused,
    ValidationFailed,
)
from apps.orders.fingerprint import make_fingerprint
from apps.orders.models import Cart, Channel, Order, OrderStatus
from apps.orders.pricing import Quote, QuoteItem
from apps.orders.rules import NEEDS_ACCOUNT, NEEDS_VERIFIED, OPTION_REASONS, Denied
from apps.orders.selectors import can_view
from apps.orders.services.checkout import submit_checkout
from apps.orders.services.placement import Address, Contact, PlaceOrderInput
from apps.payments.csp import COOP, paypal_csp
from apps.payments.selectors import pay_slot, payment_state, sdk_config
from apps.shop import selectors as shop_selectors
from apps.stock.errors import ShortStockError
from apps.storefront import coupon_context
from apps.storefront.context_processors import shell_for
from apps.storefront.forms_checkout import ORDER_NUMBER, CheckoutForm, QuoteForm, quote_values

WINDOW = 600  # 10 minutes
RETRY_AFTER_LIMIT = "600"


# --- shared helpers (also used by tracking.py) -------------------------------------------------
def harden(response: HttpResponse, *, referrer: str = "same-origin") -> HttpResponse:
    """Order pages must not be cached, leaked by Referer, or indexed (V22).

    `same-origin` (not `no-referrer`) on pages with forms: under `no-referrer` browsers post
    forms with `Origin: null` and Django's CSRF origin check refuses them. These URLs carry no
    token, and other sites still get no Referer. The `?t=` redirect uses `no-referrer`."""
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = referrer
    response["X-Robots-Tag"] = "noindex"
    return response


def unfinished_sale(order: Order) -> bool:
    """A counter sale that was never delivered (held or given up, plan-024): customers get no
    order pages for it, as "My orders" does not list it."""
    return order.channel == Channel.STORE and order.delivered_at is None


def client_ip(request: HttpRequest) -> str:
    return make_ip_key(get_client_ip(request))


def too_many(verdict: ratelimit.Result) -> HttpResponse:
    response = HttpResponse(
        gettext("Too many requests. Please try again later."),
        status=429,
        content_type="text/plain; charset=utf-8",
    )
    response["Retry-After"] = str(max(verdict.retry_after, 1))
    return harden(response)


def _lang() -> str:
    code = (get_language() or "it")[:2]
    return code if code in ("it", "en") else "it"


def _level(request: HttpRequest) -> str:
    user = request.user
    return customer_level(user if user.is_authenticated else None)  # type: ignore[arg-type]


def _msg(exc: Exception) -> str:
    """Translate the message id of an orders error and put its values in."""
    reasons = getattr(exc, "reasons", None) or [str(exc)]
    first = reasons[0]
    text = gettext(str(first))
    params = getattr(first, "params", None)
    return text % params if params else text


def _customer(request: HttpRequest) -> User | None:
    """The logged-in customer account, else None (anonymous visitors and staff)."""
    user = request.user
    if user.is_authenticated and getattr(user, "role", "") == "customer":
        return user  # type: ignore[return-value]
    return None


def _checkout_login_url() -> str:
    return f"{reverse('storefront:login')}?{urlencode({'next': reverse('storefront:checkout')})}"


def _saved_cap(request: HttpRequest, delivery: str, raw_id: Any, posted_cap: str) -> str:
    """The postcode to price with. A saved address brings its own CAP from the account (R10).
    A foreign, deleted or garbled id gives "" - the same as a missing one, so a quote tells
    nothing about other accounts' addresses."""
    user = _customer(request)
    raw = str(raw_id or "").strip()
    if user is None or not raw or delivery == "pickup":
        return posted_cap
    snap = (
        address_snapshot(user.pk, int(raw))
        if raw.isascii() and raw.isdigit() and len(raw) < 10
        else None
    )
    return snap.cap if snap else ""


# --- page context ------------------------------------------------------------------------------
def _option_cards(
    cv: CartView, option: str, *, request: HttpRequest | None = None
) -> list[dict[str, Any]]:
    titles = {
        "A": gettext("Pay in full (PayPal)"),
        "B": gettext("Deposit"),
        "C": gettext("Pay on delivery"),
    }
    texts = {
        "A": gettext("Pay the full amount online."),
        "B": gettext("Pay a deposit online, the rest on delivery or pickup."),
        "C": gettext("Pay when you receive or collect your order."),
    }
    cards = []
    missing = profile_status(_customer(request))[1] if request is not None else ()  # type: ignore[arg-type]
    for code in ("A", "B", "C"):
        verdict = cv.quote.options.get(code)
        denied = verdict is None or isinstance(verdict, Denied)
        reason = ""
        link_url = link_text = ""
        if isinstance(verdict, Denied):
            reason = gettext(OPTION_REASONS.get(verdict.reason, OPTION_REASONS["option_disabled"]))
            if verdict.reason in (NEEDS_ACCOUNT, NEEDS_VERIFIED) and request is not None:
                if not request.user.is_authenticated:
                    if verdict.reason == NEEDS_ACCOUNT and settings.CUSTOMER_ACCOUNTS_ENABLED:
                        link_url, link_text = _checkout_login_url(), gettext("Log in")
                elif missing:
                    reason = gettext(
                        "Complete your profile (mobile and an address) to use this payment option."
                    )
                    link_url = reverse("storefront:account_profile")
                    link_text = gettext("Complete your profile")
        cards.append(
            {
                "code": code,
                "title": titles[code],
                "text": texts[code],
                "enabled": not denied,
                "reason": reason,
                "link_url": link_url,
                "link_text": link_text,
                "checked": code == option and not denied,
            }
        )
    return cards


def _delivery_cards(delivery: str, q: Quote) -> list[dict[str, Any]]:
    """The methods with the fee THIS cart pays: nothing once free shipping applies."""
    names = {
        "standard": gettext("Standard delivery"),
        "express": gettext("Express delivery"),
        "pickup": gettext("Pickup in the shop"),
    }
    threshold = shop_selectors.get_settings().free_shipping_threshold
    free = threshold is not None and q.subtotal - q.coupon_discount >= threshold
    cards = []
    for m in shop_selectors.shipping_methods():
        if not m.active or m.code not in names:
            continue
        waived = m.code == delivery and q.coupon_shipping_waived > 0
        cards.append(
            {
                "code": m.code,
                "name": names[m.code],
                "fee": 0 if m.code == "pickup" or free or waived else m.fee,
                "cutoff": m.cutoff_time if m.code == "express" else None,
                "checked": m.code == delivery,
            }
        )
    return cards


SHIPPING_ERRORS = {
    "express_cap": "Express delivery is not available for this postcode.",
    "shipping_unavailable": "This delivery method is not available right now.",
}


def _page_context(
    request: HttpRequest,
    cart: Cart | None,
    *,
    delivery: str,
    cap: str,
    option: str,
    oob: bool = False,
    coupon_line: CouponLine | None = None,
    coupon_limit: str = "",
) -> dict[str, Any]:
    """Server prices for the current choices. A denied option falls back to A. The coupon is the
    session code (never a posted value); `coupon_line` replaces what the quote says and
    `coupon_limit` is the rate-limit message shown inside the coupon block."""
    level = _level(request)
    coupon = coupon_context.pricing_kwargs(request)
    cv = cart_view(cart, delivery=delivery, cap=cap, option=option, level=level, **coupon)
    if option != "A" and isinstance(cv.quote.options.get(option), Denied):
        option = "A"
        cv = cart_view(cart, delivery=delivery, cap=cap, option="A", level=level, **coupon)
    q = cv.quote
    shipping_note = ""
    if q.shipping_error:
        if q.shipping_error == "express_cap" and not cap:
            shipping_note = gettext("Enter your postcode to check Express delivery.")
        else:
            shipping_note = gettext(
                SHIPPING_ERRORS.get(q.shipping_error, SHIPPING_ERRORS["shipping_unavailable"])
            )
    return {
        "cv": cv,
        "quote": q,
        "lines": cv.lines,
        "delivery": delivery,
        "cap": cap,
        "option": option,
        "options": _option_cards(cv, option, request=request),
        "deliveries": _delivery_cards(delivery, q),
        "fingerprint": make_fingerprint(q),
        "shipping_note": shipping_note,
        "gift_lines": [ln for ln in cv.lines if ln.gift_note or ln.gift_wrap],
        "returnable": any(ln.returnable for ln in cv.lines),
        "not_returnable": [ln.name for ln in cv.lines if not ln.returnable],
        "cart_problem": any(ln.error for ln in cv.lines),
        "oob": oob,
        "notices": list(cv.notices),
        "coupon_line": coupon_line or coupon_context.line_for(request, q),
        "coupon_limit": coupon_limit,
    }


def _saved_addresses(request: HttpRequest, customer: User) -> list[Any]:
    """The customer's saved addresses, read once per request."""
    cached = getattr(request, "_co_saved", None)
    if cached is None:
        cached = request._co_saved = addresses_of(customer.pk)  # type: ignore[attr-defined]
    return cached  # type: ignore[no-any-return]


def _prefill(request: HttpRequest) -> dict[str, str]:
    user = request.user
    if not user.is_authenticated:
        return {}
    data = {"email": user.email, "name": getattr(user, "full_name", "") or ""}  # type: ignore[union-attr]
    customer = _customer(request)
    if customer is not None:
        profile = getattr(customer, "customer_profile", None)  # absent row -> None
        data["phone"] = profile.phone if profile is not None else ""
        saved = _saved_addresses(request, customer)
        if saved:
            data["saved_address"] = str(saved[0].pk)  # the default address comes first
    return data


def _address_context(request: HttpRequest, form: CheckoutForm) -> dict[str, Any]:
    """Saved-address cards for a customer; the radio shows the posted choice, else the default."""
    customer = _customer(request)
    if customer is None:
        return {"customer": None, "saved_addresses": [], "can_save_address": False}
    saved = _saved_addresses(request, customer)
    chosen = str(form["saved_address"].value() or "")
    cards = [
        {
            "id": a.pk,
            "label": a.label,
            "recipient": a.recipient_name,
            "street": a.street,
            "cap": a.cap,
            "city": a.city,
            "province": a.province,
            "checked": str(a.pk) == chosen,
        }
        for a in saved
    ]
    return {
        "customer": customer,
        "saved_addresses": cards,
        "new_checked": not any(c["checked"] for c in cards),
        "can_save_address": len(saved) < ADDRESS_LIMIT,
    }


# --- views -------------------------------------------------------------------------------------
def _closed(request: HttpRequest, status: int) -> HttpResponse:
    return harden(
        render(request, "storefront/checkout/closed.html", {"page_key": "checkout"}, status=status)
    )


def _empty(request: HttpRequest, notices: list[str], status: int = 200) -> HttpResponse:
    return harden(
        render(
            request,
            "storefront/checkout/empty.html",
            {"page_key": "checkout", "notices": notices},
            status=status,
        )
    )


@dataclass
class _Outcome:
    status: int = 200
    notices: list[str] | None = None
    retry_after: str = ""


def _render_page(
    request: HttpRequest,
    cart: Cart | None,
    form: CheckoutForm,
    *,
    key: str,
    outcome: _Outcome | None = None,
    delivery_option: tuple[str, str, str] | None = None,
    legal: LegalCodes | None = None,
) -> HttpResponse:
    outcome = outcome or _Outcome()
    if delivery_option is None:
        data = form.data if form.is_bound else form.initial
        delivery, cap, option = quote_values(data)
        cap = _saved_cap(request, delivery, data.get("saved_address"), cap)
    else:
        delivery, cap, option = delivery_option
    ctx = _page_context(request, cart, delivery=delivery, cap=cap, option=option)
    if not ctx["lines"]:
        return _empty(request, (outcome.notices or []) + ctx["notices"], status=outcome.status)
    legal = legal or shell_for(request).pages.codes
    # posted codes that are no longer the live ones: untick the box and say why
    legal_changed = form.is_bound and not accepted_current(
        # stripped, as `_place` compares the cleaned values
        form.data.get("terms_version", "").strip(),
        form.data.get("privacy_version", "").strip(),
        legal,
    )
    legal_notices = (
        [
            gettext(
                "The terms of sale or the privacy notice have changed. "
                "Please read them and tick the box again."
            )
        ]
        if legal_changed
        else []
    )
    ctx.update(
        {
            "page_key": "checkout",
            "form": form,
            "checkout_key": key,
            "notices": legal_notices + (outcome.notices or []) + ctx["notices"],
            "legal": legal,
            "legal_changed": legal_changed,
            "login_url": _checkout_login_url(),
            **_address_context(request, form),
        }
    )
    response = render(request, "storefront/checkout/checkout.html", ctx, status=outcome.status)
    if outcome.retry_after:
        response["Retry-After"] = outcome.retry_after
    return harden(response)


def _binding_key(request: HttpRequest, posted: str = "") -> str:
    binding = checkout_keys.binding(request)
    if posted and checkout_keys.is_valid(posted, binding):
        return posted
    return checkout_keys.issue(binding)


def _limits(request: HttpRequest) -> ratelimit.Result:
    scopes = [ratelimit.Scope("co:ip", client_ip(request), 10, WINDOW)]
    scopes.append(
        ratelimit.Scope(
            "co:ses", cart_session.session_hash(request.session, create=True) or "", 5, WINDOW
        )
    )
    if request.user.is_authenticated:
        scopes.append(ratelimit.Scope("co:usr", str(request.user.pk), 5, WINDOW))
    return ratelimit.check_all(scopes)


def _items(cv: CartView) -> tuple[QuoteItem, ...]:
    return tuple(QuoteItem(ln.variant_id, ln.qty, ln.gift_note, ln.gift_wrap) for ln in cv.lines)


def _input(
    request: HttpRequest,
    cv: CartView,
    form: CheckoutForm,
    key: str,
    fingerprint: str,
    legal: LegalCodes,
) -> PlaceOrderInput:
    d = form.cleaned_data
    user = request.user if request.user.is_authenticated else None
    customer = _customer(request)
    # a customer's email is the account email: a posted one is never read
    email = customer.email if customer is not None else d["email"]
    saved = d.get("saved_address")
    return PlaceOrderInput(
        items=_items(cv),
        contact=Contact(email=email, name=d["name"], phone=d["phone"]),
        address=Address(
            recipient=d["recipient"],
            street=d["street"],
            cap=d["cap"],
            city=d["city"],
            province=d["province"],
            phone=d["address_phone"],
            notes=d["notes"],
        ),
        saved_address_id=int(saved) if saved and customer is not None else None,
        delivery_method=d["delivery_method"],
        payment_option=d["payment_option"],
        language=_lang(),
        checkout_key=key,
        quote_fingerprint=fingerprint,
        terms_version=legal.terms,
        privacy_version=legal.privacy,
        placed_ip_key=client_ip(request),
        placed_session_hash=cart_session.session_hash(request.session, create=True) or "",
        user=user,  # type: ignore[arg-type]
        coupon_code=coupon_session.get_code(request),  # the session, never the form (K14)
    )


def _apply_errors(form: CheckoutForm, exc: ValidationFailed) -> None:
    for field, texts in exc.errors.items():
        target = "street" if field == "address" else field
        for message in texts:
            text = gettext(str(message))
            form.add_error(target if target in form.fields else None, text)


def _place(request: HttpRequest, cart: Cart) -> HttpResponse:
    form = CheckoutForm(request.POST, user=_customer(request))
    posted_key = request.POST.get("checkout_key", "")
    key = _binding_key(request, posted_key)  # what the page shows again after a refusal
    if not form.is_valid():
        return _render_page(request, cart, form, key=key, outcome=_Outcome(422))
    d = form.cleaned_data
    legal = shell_for(request).pages.codes
    # A key that already has an order is a replayed submit: `submit_checkout` answers it with that
    # order (or refuses), so newer texts must not turn it into a refusal here.
    # Only for the visitor's own key: a foreign one must not tell whether it has an order.
    replay = bool(posted_key) and key == posted_key
    if not accepted_current(d["terms_version"], d["privacy_version"], legal) and not (
        replay and Order.objects.filter(checkout_key=posted_key).exists()
    ):
        return _render_page(request, cart, form, key=key, outcome=_Outcome(409), legal=legal)
    # price and total fields posted by a browser are never read: the server re-quotes
    cap = _saved_cap(request, d["delivery_method"], d.get("saved_address"), d["cap"])
    cap = "" if d["delivery_method"] == "pickup" else cap
    cv = cart_view(
        cart,
        delivery=d["delivery_method"],
        cap=cap,
        option=d["payment_option"],
        level=_level(request),
    )
    # key and fingerprint as posted: never swapped
    inp = _input(request, cv, form, posted_key, d["quote_fingerprint"], legal)
    try:
        placed = submit_checkout(inp, cart=cart)
    except ValidationFailed as exc:
        _apply_errors(form, exc)
        return _render_page(request, cart, form, key=key, outcome=_Outcome(422))
    except OptionNotAllowed as exc:
        text = OPTION_REASONS.get(exc.reason)
        notice = gettext(text) if text else _msg(exc)
        fallback = (d["delivery_method"], cap, "A")
        return _render_page(
            request, cart, form, key=key, outcome=_Outcome(400, [notice]), delivery_option=fallback
        )
    except CouponRefused as exc:  # before PriceChanged: it is the more specific refusal (K15)
        key_name = exc.code or coupon_rules.INVALID
        if coupon_messages.is_hard(key_name):  # K24: a dead code leaves the session
            coupon_session.clear_code(request)
        text = coupon_messages.message_for(key_name)
        return _render_page(request, cart, form, key=key, outcome=_Outcome(409, [text]))
    except OfferChanged as exc:  # before PriceChanged: it is the more specific refusal (OF14)
        text = (
            gettext("The offer has ended, price updated.")
            if exc.reason == "ended"
            else gettext("The offer has changed, prices updated.")
        )
        return _render_page(request, cart, form, key=key, outcome=_Outcome(409, [text]))
    except PriceChanged as exc:
        return _render_page(request, cart, form, key=key, outcome=_Outcome(409, [_msg(exc)]))
    except (QuoteRefused, ShortStockError) as exc:
        dropped = cart_services.drop_unbuyable(cart)
        notice = (
            _msg(exc)
            if isinstance(exc, QuoteRefused)
            else gettext("Some items are no longer available in the quantity you chose.")
        )
        return _render_page(request, cart, form, key=key, outcome=_Outcome(409, [notice, *dropped]))
    except CheckoutKeyUsed as exc:
        fresh = checkout_keys.issue(checkout_keys.binding(request))
        return _render_page(request, cart, form, key=fresh, outcome=_Outcome(409, [_msg(exc)]))
    except LimitReached as exc:
        return _render_page(
            request,
            cart,
            form,
            key=key,
            outcome=_Outcome(429, [_msg(exc)], retry_after=RETRY_AFTER_LIMIT),
        )
    order = placed.order
    coupon_session.clear_code(request)  # used up by this order, also on the replay path
    tokens.set_grant(request.session, order.pk, order.access_token_hash)  # also on a replay
    _keep_address(request, d)
    return _see_other(reverse("storefront:checkout_done", args=[order.number]))


def _keep_address(request: HttpRequest, d: dict[str, Any]) -> None:
    """After the order is placed: save a hand-typed address to the account when asked. Never
    fails the order; tells the customer when it could not be saved (e.g. the limit)."""
    customer = _customer(request)
    if (
        customer is None
        or not d.get("save_address")
        or d.get("saved_address")
        or d["delivery_method"] == "pickup"
    ):
        return
    snapshot = AddressSnapshot(
        recipient=d["recipient"] or d["name"],
        street=d["street"],
        cap=d["cap"],
        city=d["city"],
        province=d["province"],
        phone=d["address_phone"] or d["phone"],  # the next order may use it as it is
        notes=d["notes"],
    )
    if not save_checkout_address(customer, snapshot):
        if len(addresses_of(customer.pk)) >= ADDRESS_LIMIT:
            text = gettext(
                "Your order was placed, but the address was not saved to your account "
                "(you can keep up to %(n)s addresses)."
            ) % {"n": ADDRESS_LIMIT}
        else:
            text = gettext("Your order was placed, but the address was not saved to your account.")
        messages.warning(request, text)


def _see_other(url: str) -> HttpResponse:
    response = HttpResponse(status=303)
    response["Location"] = url
    return harden(response)


@require_http_methods(["GET", "HEAD", "POST"])
def checkout(request: HttpRequest) -> HttpResponse:
    posting = request.method == "POST"
    if not gate.checkout_open():
        return _closed(request, 403 if posting else 200)
    if posting:
        verdict = _limits(request)  # outside any transaction
        if not verdict.allowed:
            cart = current_cart(request)  # a refused request must not create a Cart row
            response = _render_page(
                request,
                cart,
                CheckoutForm(request.POST, user=_customer(request)),
                key=_binding_key(request, request.POST.get("checkout_key", "")),
                outcome=_Outcome(
                    429,
                    [gettext("Too many attempts. Please try again in a few minutes.")],
                    retry_after=str(max(verdict.retry_after, 1)),
                ),
            )
            return response
        cart = current_cart(request)
        if cart is None:  # nothing was ever added: the empty page, no Cart row
            return _render_page(
                request,
                None,
                CheckoutForm(request.POST, user=_customer(request)),
                key=_binding_key(request, request.POST.get("checkout_key", "")),
                outcome=_Outcome(422),
            )
        return _place(request, cart)

    cart = current_cart(request)
    notices = cart_services.drop_unbuyable(cart) if cart is not None else []
    form = CheckoutForm(
        initial={"delivery_method": "standard", **_prefill(request)}, user=_customer(request)
    )
    return _render_page(
        request,
        cart,
        form,
        key=_binding_key(request),
        outcome=_Outcome(200, notices),
        delivery_option=(
            "standard",
            _saved_cap(request, "standard", form.initial.get("saved_address"), ""),
            "A",
        ),
    )


@require_POST
def checkout_quote(request: HttpRequest) -> HttpResponse:
    if not gate.checkout_open():
        return _closed(request, 403)
    verdict = ratelimit.hit("coq:ip", client_ip(request), limit=60, window_seconds=WINDOW)
    if not verdict.allowed:
        return too_many(verdict)
    delivery, cap, option = QuoteForm(request.POST).values()
    cap = _saved_cap(request, delivery, request.POST.get("saved_address"), cap)
    ctx = _page_context(
        request, current_cart(request), delivery=delivery, cap=cap, option=option, oob=True
    )
    # htmx swaps 200 only: a problem is shown as a notice inside the summary, never as a 4xx
    return harden(render(request, "storefront/checkout/_summary.html", ctx))


def _order_or_404(request: HttpRequest, number: str) -> Order:
    if not ORDER_NUMBER.match(number):
        raise Http404
    order = Order.objects.filter(number=number).first()
    if order is None or not can_view(request, order) or unfinished_sale(order):
        raise Http404
    return order


@require_http_methods(["GET", "HEAD"])
def checkout_done(request: HttpRequest, number: str) -> HttpResponse:
    try:
        order = _order_or_404(request, number)
    except Http404:
        if not ORDER_NUMBER.match(number):
            raise
        # paid, then confirmed in the background: the order page offers a new link (or opens)
        return _see_other(reverse("storefront:order", args=[number]))
    waiting = order.payment_option != "C"
    template = (
        "storefront/checkout/done_waiting.html"
        if waiting
        else "storefront/checkout/done_received.html"
    )
    ctx = {
        "page_key": "checkout",
        "order": order,
        "expires_at": order.expires_at,
        "tracking_url": reverse("storefront:order", args=[order.number]),
    }
    slot = pay_slot(order, request) if waiting else None
    if waiting:
        pay_state = payment_state(order)
        if pay_state == "none" and order.status != OrderStatus.NEW:
            # expired or cancelled: "we have reserved your items" is no longer true
            return _see_other(reverse("storefront:order", args=[order.number]))
        ctx.update({"slot": slot, "pay_state": pay_state})
    if slot is not None:  # only this response may load PayPal's SDK (S21)
        ctx.update({"csp_nonce": get_nonce(request), "sdk": sdk_config(order)})
    response = harden(render(request, template, ctx))
    if slot is not None:
        response._csp_config = paypal_csp()  # type: ignore[attr-defined]
        response["Cross-Origin-Opener-Policy"] = COOP
    return response
