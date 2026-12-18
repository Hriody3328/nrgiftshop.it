"""Who is who, for coupons (plan-011 K1, K10, D6, D12). Pure helpers, no queries.

* `normalize_code`  : typed text -> the stored form, or None when it fails the K1 format.
* `email_key`       : lower-case, trimmed, `+tag` cut from the local part ("" if not an email).
* `email_hash`      : salted HMAC of an email key; the only form of an email a CouponUse keeps.
* `customer_for_user`: the `CustomerRef` of a logged-in shopper (None for anonymous).
"""

from typing import Any

from django.conf import settings
from django.utils.crypto import salted_hmac

from apps.orders.pricing import CustomerRef

from .models import CODE_RE

_HMAC_SALT = "marketing.coupon.email"


def normalize_code(raw: str | None) -> str | None:
    """`strip().upper()`; None when it does not match `^[A-Z0-9][A-Z0-9-]{2,39}$` (K1). A None
    result must be refused WITHOUT any database lookup."""
    code = (raw or "").strip().upper()
    return code if CODE_RE.fullmatch(code) else None


def email_key(email: str | None) -> str:
    """Lower-case, trimmed, `+tag` dropped from the local part. Gmail dots are kept (accepted).
    Anything without exactly one usable `@` gives ""."""
    value = (email or "").strip().lower()
    local, sep, domain = value.rpartition("@")
    if not sep or not local or not domain:
        return ""
    local = local.split("+", 1)[0]
    return f"{local}@{domain}" if local else ""


def email_hash(key: str) -> str:
    """Salted HMAC-SHA256 hex (64 chars) of an `email_key`; "" for an empty key."""
    if not key:
        return ""
    return salted_hmac(
        _HMAC_SALT, key, secret=settings.IP_HASH_SALT, algorithm="sha256"
    ).hexdigest()


def keys_of(customer: CustomerRef | None) -> tuple[str, ...]:
    """The distinct email keys of a customer (account email and order email)."""
    if customer is None:
        return ()
    return tuple(dict.fromkeys(k for k in (email_key(e) for e in customer.emails) if k))


def hashes_of(customer: CustomerRef | None) -> tuple[str, ...]:
    return tuple(email_hash(k) for k in keys_of(customer))


def customer_for_user(user: Any) -> CustomerRef | None:
    """The identity of a logged-in shopper (staff count as users too); None for anonymous."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    email = (getattr(user, "email", "") or "").strip().lower()
    return CustomerRef(user_id=user.pk, emails=(email,) if email else ())


def mask_code(code: str) -> str:
    """A personal code for anyone but its owner (portal staff): `NR-` kept, the rest hidden but
    the last two characters, so a code can be told apart without being redeemed."""
    prefix = "NR-" if code.startswith("NR-") else ""
    rest = code[len(prefix) :]
    return prefix + "\u2022" * max(len(rest) - 2, 0) + rest[-2:]
