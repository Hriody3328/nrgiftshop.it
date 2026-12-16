"""Checkout (plan-005 Build B4): the page, the HTMX quote, the placing POST and the done page.

Thin by design (D0008): the form checks shape, `submit_checkout` owns every rule, this module maps
exceptions to status codes. Rate limits are hit here, before any transaction. There is NO path in
this module (or the storefront) that pays or confirms an order: A / B orders wait for plan-006.
"""

from dataclasses import dataclass
from typing import Any

from allauth.core.internal.httpkit import get_client_ip
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.middleware.csp import get_nonce
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import get_language, gettext
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.selectors import customer_level
from apps.audit.context import ip_key as make_ip_key
from apps.core import ratelimit
from apps.orders import gate, tokens
from apps.orders.cart import checkout_keys
from apps.orders.cart import services as cart_services
from apps.orders.cart import session as cart_session
from apps.orders.cart.selectors import CartView, cart_view, current_cart
from apps.orders.errors import (
    CheckoutKeyUsed,
    LimitReached,
    OptionNotAllowed,
    PriceChanged,
    QuoteRefused,
    ValidationFailed,
)
from apps.orders.fingerprint import make_fingerprint
from apps.orders.models import Cart, Order
from apps.orders.pricing import QuoteItem
from apps.orders.rules import OPTION_REASONS, Denied
from apps.orders.selectors import can_view
from apps.orders.services.checkout import submit_checkout
from apps.orders.services.placement import Address, Contact, PlaceOrderInput
from apps.payments.csp import COOP, paypal_csp
from apps.payments.selectors import pay_slot, payment_state, sdk_config
from apps.shop import selectors as shop_selectors
from apps.stock.errors import ShortStockError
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


# --- page context ------------------------------------------------------------------------------
def _option_cards(cv: CartView, option: str) -> list[dict[str, Any]]:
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
    for code in ("A", "B", "C"):
        verdict = cv.quote.options.get(code)
        denied = verdict is None or isinstance(verdict, Denied)
        reason = ""
        if isinstance(verdict, Denied):
            reason = gettext(OPTION_REASONS.get(verdict.reason, OPTION_REASONS["option_disabled"]))
        cards.append(
            {
                "code": code,
                "title": titles[code],
                "text": texts[code],
                "enabled": not denied,
                "reason": reason,
                "checked": code == option and not denied,
            }
        )
    return cards


def _delivery_cards(delivery: str) -> list[dict[str, Any]]:
    names = {
        "standard": gettext("Standard delivery"),
        "express": gettext("Express delivery"),
        "pickup": gettext("Pickup in the shop"),
    }
    cards = []
    for m in shop_selectors.shipping_methods():
        if not m.active or m.code not in names:
            continue
        cards.append(
            {
                "code": m.code,
                "name": names[m.code],
                "fee": m.fee,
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
) -> dict[str, Any]:
    """Server prices for the current choices. A denied option falls back to A."""
    level = _level(request)
    cv = cart_view(cart, delivery=delivery, cap=cap, option=option, level=level)
    if option != "A" and isinstance(cv.quote.options.get(option), Denied):
        option = "A"
        cv = cart_view(cart, delivery=delivery, cap=cap, option="A", level=level)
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
        "options": _option_cards(cv, option),
        "deliveries": _delivery_cards(delivery),
        "fingerprint": make_fingerprint(q),
        "shipping_note": shipping_note,
        "gift_lines": [ln for ln in cv.lines if ln.gift_note or ln.gift_wrap],
        "oob": oob,
        "notices": list(cv.notices),
    }


def _prefill(request: HttpRequest) -> dict[str, str]:
    user = request.user
    if not user.is_authenticated:
        return {}
    return {"email": user.email, "name": getattr(user, "full_name", "") or ""}  # type: ignore[union-attr]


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
) -> HttpResponse:
    outcome = outcome or _Outcome()
    delivery, cap, option = delivery_option or quote_values(form.data if form.is_bound else {})
    ctx = _page_context(request, cart, delivery=delivery, cap=cap, option=option)
    if not ctx["lines"]:
        return _empty(request, (outcome.notices or []) + ctx["notices"], status=outcome.status)
    ctx.update(
        {
            "page_key": "checkout",
            "form": form,
            "checkout_key": key,
            "notices": (outcome.notices or []) + ctx["notices"],
            "legal_version": settings.LEGAL_VERSION,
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
    request: HttpRequest, cv: CartView, form: CheckoutForm, key: str, fingerprint: str
) -> PlaceOrderInput:
    d = form.cleaned_data
    user = request.user if request.user.is_authenticated else None
    return PlaceOrderInput(
        items=_items(cv),
        contact=Contact(email=d["email"], name=d["name"], phone=d["phone"]),
        address=Address(
            recipient=d["recipient"],
            street=d["street"],
            cap=d["cap"],
            city=d["city"],
            province=d["province"],
            phone=d["address_phone"],
            notes=d["notes"],
        ),
        delivery_method=d["delivery_method"],
        payment_option=d["payment_option"],
        language=_lang(),
        checkout_key=key,
        quote_fingerprint=fingerprint,
        terms_version=settings.LEGAL_VERSION,
        privacy_version=settings.LEGAL_VERSION,
        placed_ip_key=client_ip(request),
        placed_session_hash=cart_session.session_hash(request.session, create=True) or "",
        user=user,  # type: ignore[arg-type]
    )


def _apply_errors(form: CheckoutForm, exc: ValidationFailed) -> None:
    for field, messages in exc.errors.items():
        target = "street" if field == "address" else field
        for message in messages:
            text = gettext(str(message))
            form.add_error(target if target in form.fields else None, text)


def _place(request: HttpRequest, cart: Cart) -> HttpResponse:
    form = CheckoutForm(request.POST)
    posted_key = request.POST.get("checkout_key", "")
    key = _binding_key(request, posted_key)  # what the page shows again after a refusal
    if not form.is_valid():
        return _render_page(request, cart, form, key=key, outcome=_Outcome(422))
    d = form.cleaned_data
    # price and total fields posted by a browser are never read: the server re-quotes
    cv = cart_view(
        cart,
        delivery=d["delivery_method"],
        cap="" if d["delivery_method"] == "pickup" else d["cap"],
        option=d["payment_option"],
        level=_level(request),
    )
    inp = _input(request, cv, form, posted_key, d["quote_fingerprint"])  # as posted: never swapped
    try:
        placed = submit_checkout(inp, cart=cart)
    except ValidationFailed as exc:
        _apply_errors(form, exc)
        return _render_page(request, cart, form, key=key, outcome=_Outcome(422))
    except OptionNotAllowed as exc:
        text = OPTION_REASONS.get(exc.reason)
        notice = gettext(text) if text else _msg(exc)
        fallback = (d["delivery_method"], "" if d["delivery_method"] == "pickup" else d["cap"], "A")
        return _render_page(
            request, cart, form, key=key, outcome=_Outcome(400, [notice]), delivery_option=fallback
        )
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
    tokens.set_grant(request.session, order.pk, order.access_token_hash)  # also on a replay
    return _see_other(reverse("storefront:checkout_done", args=[order.number]))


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
                CheckoutForm(request.POST),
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
                CheckoutForm(request.POST),
                key=_binding_key(request, request.POST.get("checkout_key", "")),
                outcome=_Outcome(422),
            )
        return _place(request, cart)

    cart = current_cart(request)
    notices = cart_services.drop_unbuyable(cart) if cart is not None else []
    form = CheckoutForm(initial={"delivery_method": "standard", **_prefill(request)})
    return _render_page(
        request,
        cart,
        form,
        key=_binding_key(request),
        outcome=_Outcome(200, notices),
        delivery_option=("standard", "", "A"),
    )


@require_POST
def checkout_quote(request: HttpRequest) -> HttpResponse:
    if not gate.checkout_open():
        return _closed(request, 403)
    verdict = ratelimit.hit("coq:ip", client_ip(request), limit=60, window_seconds=WINDOW)
    if not verdict.allowed:
        return too_many(verdict)
    delivery, cap, option = QuoteForm(request.POST).values()
    ctx = _page_context(
        request, current_cart(request), delivery=delivery, cap=cap, option=option, oob=True
    )
    # htmx swaps 200 only: a problem is shown as a notice inside the summary, never as a 4xx
    return harden(render(request, "storefront/checkout/_summary.html", ctx))


def _order_or_404(request: HttpRequest, number: str) -> Order:
    if not ORDER_NUMBER.match(number):
        raise Http404
    order = Order.objects.filter(number=number).first()
    if order is None or not can_view(request, order):
        raise Http404
    return order


@require_http_methods(["GET", "HEAD"])
def checkout_done(request: HttpRequest, number: str) -> HttpResponse:
    order = _order_or_404(request, number)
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
        ctx.update({"slot": slot, "pay_state": payment_state(order)})
    if slot is not None:  # only this response may load PayPal's SDK (S21)
        ctx.update({"csp_nonce": get_nonce(request), "sdk": sdk_config(order)})
    response = harden(render(request, template, ctx))
    if slot is not None:
        response._csp_config = paypal_csp()  # type: ignore[attr-defined]
        response["Cross-Origin-Opener-Policy"] = COOP
    return response
