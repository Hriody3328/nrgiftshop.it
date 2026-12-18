"""Signed quote fingerprint (plan-005 O14, V30). The browser hands it back at submit; the server
re-quotes and only COMPARES. It is never read as a price."""

import hmac
import json
from typing import Any

from django.core import signing

from .pricing import Quote

SALT = "orders.quote"


def canonical(quote: Quote) -> dict[str, Any]:
    """Everything that must not change between the page and the submit."""
    return {
        "lines": sorted(
            [ln.variant_id, ln.qty, str(ln.unit_price), bool(ln.gift_wrap), str(ln.coupon_share)]
            for ln in quote.lines
        ),
        "subtotal": str(quote.subtotal),
        "discount": str(quote.coupon_discount),
        "coupon_code": quote.coupon_code,
        "coupon_stamp": quote.coupon_stamp,
        "coupon_waived": str(quote.coupon_shipping_waived),
        "shipping": str(quote.shipping_fee),
        "total": str(quote.total),
        "deposit": str(quote.deposit),
        "delivery": quote.delivery_method,
        "option": quote.payment_option,
        "payments_stamp": quote.payments_stamp,
        "shipping_stamp": quote.shipping_stamp,
    }


def _dump(data: object) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def make_fingerprint(quote: Quote) -> str:
    return signing.dumps(canonical(quote), salt=SALT, compress=True)


def check_fingerprint(token: object, quote: Quote, *, max_age: int | None = None) -> bool:
    """True only for a genuine token whose content equals this quote. Anything else is False."""
    if not isinstance(token, str) or not token:
        return False
    try:
        data = signing.loads(token, salt=SALT, max_age=max_age)
    except signing.BadSignature:  # also SignatureExpired
        return False
    except Exception:
        return False
    return hmac.compare_digest(_dump(data), _dump(canonical(quote)))


def coupon_differs(token: object, quote: Quote, *, max_age: int | None = None) -> bool:
    """True when the token is genuine and its coupon fields (code, discount, waived shipping)
    differ from this quote (R5). A forged or unreadable token is False: no specific refusal."""
    if not isinstance(token, str) or not token:
        return False
    try:
        data = signing.loads(token, salt=SALT, max_age=max_age)
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    now = canonical(quote)
    return any(data.get(k) != now[k] for k in ("coupon_code", "discount", "coupon_waived"))
