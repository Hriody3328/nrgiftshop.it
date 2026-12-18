"""The shopper's coupon code in the session (plan-011 Approach, K23).

`get_code` / `set_code` / `clear_code` keep ONE normalised code under `session["coupon_code"]`
(survives login `cycle_key()`; no Cart row). `check_rate(request)` is the single rate-limit helper
for apply and link capture: call it from a view or middleware, never inside a transaction.
"""

from allauth.core.internal.httpkit import get_client_ip
from django.http import HttpRequest

from apps.audit.context import ip_key
from apps.core import ratelimit
from apps.orders.cart import session as cart_session

from .identity import normalize_code

SESSION_KEY = "coupon_code"
WINDOW = 10 * 60  # seconds


def get_code(request: HttpRequest) -> str:
    """The stored code, or "" (a value failing the K1 format is treated as absent)."""
    return normalize_code(request.session.get(SESSION_KEY)) or ""


def set_code(request: HttpRequest, code: str) -> str:
    """Store the normalised code (replaces a previous one, K13). Returns it, or "" and stores
    nothing when it fails K1."""
    normal = normalize_code(code)
    if normal is None:
        return ""
    request.session[SESSION_KEY] = normal
    return normal


def clear_code(request: HttpRequest) -> None:
    request.session.pop(SESSION_KEY, None)


def check_rate(request: HttpRequest) -> ratelimit.Result:
    """K23: `cpn:ses` 10 and `cpn:usr` 10 per 10 min (per client) first, then the shared
    `cpn:ip` 20 per 10 min only when those allow, so one client cannot fill the shared bucket.
    `result.allowed` False -> apply answers 429 (HTMX: 200 with the limit message), a `?coupon=`
    link is dropped silently."""
    ses = cart_session.session_hash(request.session, create=True) or ""
    scopes = [ratelimit.Scope("cpn:ses", ses, 10, WINDOW)]
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        scopes.append(ratelimit.Scope("cpn:usr", str(user.pk), 10, WINDOW))
    verdict = ratelimit.check_all(scopes)
    if not verdict.allowed:
        return verdict
    return ratelimit.check_all(
        [ratelimit.Scope("cpn:ip", ip_key(get_client_ip(request)), 20, WINDOW)]
    )
