"""The PayPal Content-Security-Policy and COOP for the two pages that load the SDK (S21, R5).

Built at request time from `settings.SECURE_CSP`, so the strict global policy stays the single
source: PayPal's hosts are ADDED to six directives and a nonce is added to `script-src` and
`style-src`; every other directive (`frame-ancestors`, `object-src`, `base-uri`, ...) is kept.
Hosts checked 2026-12-16 on PayPal's JS SDK v5 "Best practices" page (plan-006 R5).
"""

import copy
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils.csp import CSP

PAYPAL_HOSTS = ("https://*.paypal.com", "https://*.paypalobjects.com")
_WITH_HOSTS = ("script-src", "connect-src", "frame-src", "child-src", "img-src", "style-src")
_WITH_NONCE = ("script-src", "style-src")
COOP = "same-origin-allow-popups"


def paypal_csp() -> dict[str, Any]:
    """A copy of `SECURE_CSP` plus PayPal's hosts and a nonce. A directive that the global policy
    leaves out falls back to `default-src` in the browser, so it starts from that list here."""
    base: dict[str, Any] = copy.deepcopy(dict(settings.SECURE_CSP))
    fallback = list(base.get("default-src") or [CSP.SELF])
    for name in _WITH_HOSTS:
        values = list(base.get(name) or fallback)
        values += [h for h in PAYPAL_HOSTS if h not in values]
        base[name] = values
    for name in _WITH_NONCE:
        if CSP.NONCE not in base[name]:
            base[name].append(CSP.NONCE)
    return base


def with_paypal_csp(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Decorator for the A/B done page and the pay page ONLY: the PayPal policy and COOP
    `same-origin-allow-popups` (the popup keeps a handle on this window). Same mechanism as
    `django.views.decorators.csp.csp_override`, but the dict is built per request."""

    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        response = view(request, *args, **kwargs)
        response._csp_config = paypal_csp()  # type: ignore[attr-defined]
        response["Cross-Origin-Opener-Policy"] = COOP
        return response

    return wrapped
