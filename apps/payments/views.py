"""The three public PayPal endpoints (plan-006 §API contract). Thin on purpose (D0008).

Create and capture: session + Django CSRF, JSON in and out, never HTML. The browser sends an
order number and a purpose (create) or the PayPal order id in the URL (capture): nothing else is
ever read from the request (S1). Access is the orders app's `can_view`, else a live QR pay grant
(balance only); anything else is the same 404 as a missing order (S12). Rate limits run before any
transaction: per-client scopes first, the per-order scope only once access is proved. The webhook
takes no session, no CSRF and sets no cookie; WP4's service verifies it.
Nothing from a request body is logged or echoed.
"""

import hashlib
from collections.abc import Callable
from datetime import datetime
from functools import wraps
from typing import Any

from allauth.core.internal.httpkit import get_client_ip
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.audit.context import ip_key as make_ip_key
from apps.core import ratelimit
from apps.orders.models import Channel, Order
from apps.orders.selectors import can_view
from apps.orders.services import pay_token
from integrations.paypal import is_configured

from . import selectors
from .errors import (
    PaymentsError,
    WebhookRejected,
    WebhookVerifyUnavailable,
)
from .forms import BadRequest, parse_create, valid_paypal_order_id
from .services import attempts, webhooks
from .services.attempts import Access

WINDOW = 600  # seconds
IP_LIMIT = 40
SESSION_LIMIT = 30
ORDER_LIMIT = 15
WEBHOOK_IP_LIMIT = 30  # per minute: PayPal sends a few events a minute at most


def _json(data: dict[str, Any], status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status)


def _not_found() -> JsonResponse:
    return _json({"code": "not_found"}, 404)


def _error(exc: PaymentsError) -> JsonResponse:
    body: dict[str, Any] = {"code": exc.code}
    if exc.restart:
        body["restart"] = True
    return _json(body, exc.status)


def _too_many(verdict: ratelimit.Result) -> JsonResponse:
    response = _json({"code": "rate_limited"}, 429)
    response["Retry-After"] = str(max(verdict.retry_after, 1))
    return response


def _post_only(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """POST only (405 otherwise) and `Cache-Control: no-store` on every answer."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        response = require_POST(view)(request, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    return wrapper


def _client_scopes(request: HttpRequest, prefix: str) -> list[ratelimit.Scope]:
    scopes = [
        ratelimit.Scope(f"{prefix}:ip", make_ip_key(get_client_ip(request)), IP_LIMIT, WINDOW)
    ]
    key = request.session.session_key
    if key:
        digest = hashlib.sha256(key.encode()).hexdigest()
        scopes.append(ratelimit.Scope(f"{prefix}:ses", digest, SESSION_LIMIT, WINDOW))
    return scopes


def _client_limited(request: HttpRequest, prefix: str) -> ratelimit.Result | None:
    """The per-client scopes (IP, session). None = allowed. Runs first, before any lookup."""
    verdict = ratelimit.check_all(_client_scopes(request, prefix))
    return None if verdict.allowed else verdict


def _order_limited(prefix: str, shared_key: str) -> ratelimit.Result | None:
    """The shared per-order scope. Hit only AFTER the caller proved access to that order, so a
    stranger's guesses (all 404) can never fill the real customer's bucket. None = allowed."""
    shared = ratelimit.hit(f"{prefix}:obj", shared_key, limit=ORDER_LIMIT, window_seconds=WINDOW)
    return None if shared.allowed else shared


def _access(request: HttpRequest, order: Order) -> tuple[Access, datetime | None] | None:
    """What the caller proved for this order, or None (then the answer is 404). Reads only.
    A counter sale that is not delivered is paid through the pay grant only (plan-024)."""
    held = order.channel == Channel.STORE and order.delivered_at is None
    if not held and can_view(request, order):
        return Access.VIEW, None
    expires = pay_token.pay_grant_expiry(request.session, order)
    if expires is not None:
        return Access.PAY, expires
    return None


@_post_only
def create_attempt(request: HttpRequest) -> HttpResponse:
    """POST /payments/paypal/attempts/ -> 201 {"paypal_order_id"}."""
    if not is_configured():
        return _json({"code": "not_configured"}, 503)
    try:
        number, purpose = parse_create(request.body)
    except BadRequest:
        return _json({"code": "bad_request"}, 400)
    verdict = _client_limited(request, "pay:new")
    if verdict is not None:
        return _too_many(verdict)
    order = selectors.order_by_number(number)
    granted = _access(request, order) if order is not None else None
    if granted is None:
        return _not_found()
    access, grant_expires_at = granted
    bucket = number
    if access == Access.PAY:  # a new QR starts with a clean bucket
        bucket = f"{number}:{order.pay_token_hash[:16]}"
    verdict = _order_limited("pay:new", bucket)
    if verdict is not None:
        return _too_many(verdict)
    user = request.user if request.user.is_authenticated else None
    session_key = request.session.session_key or ""
    try:
        paypal_order_id = attempts.create_attempt(
            number,
            purpose,
            access=access,
            user=user,  # type: ignore[arg-type]
            session_hash=hashlib.sha256(session_key.encode()).hexdigest() if session_key else "",
            grant_expires_at=grant_expires_at,
        )
    except PaymentsError as exc:
        return _error(exc)
    return _json({"paypal_order_id": paypal_order_id}, 201)


@_post_only
def capture_attempt(request: HttpRequest, paypal_order_id: str) -> HttpResponse:
    """POST /payments/paypal/attempts/<id>/capture/ -> 200 {"result","order_number","balance_due"}.
    The body is never read (S1)."""
    if not is_configured():
        return _json({"code": "not_configured"}, 503)
    if not valid_paypal_order_id(paypal_order_id):
        return _not_found()
    verdict = _client_limited(request, "pay:cap")
    if verdict is not None:
        return _too_many(verdict)
    order = selectors.order_for_paypal_order(paypal_order_id)
    granted = _access(request, order) if order is not None else None
    if granted is None:
        return _not_found()
    verdict = _order_limited("pay:cap", paypal_order_id)
    if verdict is not None:
        return _too_many(verdict)
    try:
        result = attempts.capture_attempt(
            paypal_order_id, access=granted[0], session=request.session
        )
    except PaymentsError as exc:
        return _error(exc)
    return _json(
        {
            "result": result.result,
            "order_number": result.order_number,
            "balance_due": f"{result.balance_due:.2f}",
        }
    )


@csrf_exempt
@_post_only
def webhook(request: HttpRequest) -> HttpResponse:
    """POST /payments/paypal/webhook/ -> 200 empty; 400 rejected; 500 verify unavailable (PayPal
    retries); 429 over the per-IP limit."""
    ip = make_ip_key(get_client_ip(request))
    verdict = ratelimit.hit("pay:hook:ip", ip, limit=WEBHOOK_IP_LIMIT, window_seconds=60)
    if not verdict.allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(max(verdict.retry_after, 1))
        return response
    try:
        webhooks.receive_event(raw_body=request.body, headers=request.headers, client_ip=ip)
    except WebhookRejected:
        return HttpResponse(status=400)
    except WebhookVerifyUnavailable:
        return HttpResponse(status=500)
    return HttpResponse(status=200)
