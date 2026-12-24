"""Signed quote fingerprint (plan-005 O14, V30). The browser hands it back at submit; the server
re-quotes and only COMPARES. It is never read as a price."""

import hmac
import json
from typing import Any

from django.core import signing

from .pricing import Quote

SALT = "orders.quote"


def _offer(entry: Any) -> list[Any]:
    """One `quote.offers` entry as JSON-safe `[id, qty, price, stamp]` (a provider may hand a
    Decimal or a datetime: `signing.dumps` must never raise)."""
    line_id, qty, price, stamp = entry
    return [int(line_id), int(qty), str(price), str(stamp)]


def canonical(quote: Quote) -> dict[str, Any]:
    """Everything that must not change between the page and the submit."""
    return {
        "lines": sorted(
            [
                ln.variant_id,
                ln.qty,
                str(ln.unit_price),
                bool(ln.gift_wrap),
                str(ln.coupon_share),
                ln.offer_line_id or 0,
            ]
            for ln in quote.lines
        ),
        "offers": [_offer(o) for o in sorted(quote.offers)],
        "savings": str(quote.savings),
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


def offer_differs(token: object, quote: Quote, *, max_age: int | None = None) -> str | None:
    """Why the offers of a genuine token differ from this quote: "ended" when an offer line of
    the token is gone, "changed" for any other difference, None when equal (or the token is
    forged / unreadable: no specific refusal)."""
    if not isinstance(token, str) or not token:
        return None
    try:
        data = signing.loads(token, salt=SALT, max_age=max_age)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    then = [list(o) for o in data.get("offers") or []]
    now = [list(o) for o in sorted(quote.offers)]
    if then == now:
        return None
    live = {o[0] for o in now}
    if any(o[0] not in live for o in then):
        return "ended"
    return "changed"
