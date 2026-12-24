"""`place_order` (F5, O1-O6, O12, O14, V18, V25): the one atomic step that turns a basket into an
order. Lock order: 0 advisory locks -> settings row (FOR SHARE, options B / C only, R1-2)
-> idempotency -> Order row (created here) -> ONE lock_stock. No path locks an Order and then
the settings row.

Nothing is created unless every check passes: a price change, a forged option, a limit, a taken
`checkout_key` or short stock all leave the database as it was. No email is sent here (Build B).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection, transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import User
from apps.accounts.selectors import address_snapshot, customer_level
from apps.core.privacy import ERASED_DOMAIN
from apps.shop import selectors as shop_selectors
from apps.shop.services.locks import share_settings
from apps.stock.errors import ShortStockError
from apps.stock.services import reservations

from .. import pricing_providers, tokens
from ..errors import (
    CheckoutKeyUsed,
    CouponRefused,
    LimitReached,
    Msg,
    OfferChanged,
    OptionNotAllowed,
    PriceChanged,
    QuoteRefused,
    ValidationFailed,
)
from ..fingerprint import check_fingerprint, coupon_differs, offer_differs
from ..models import MAX_MONEY, Order, OrderStatus
from ..pricing import SHORT_STOCK, CustomerRef, Quote, QuoteItem, quote
from ..rules import Denied
from ..selectors import build_context, open_unpaid_counts
from ._common import add_event, log, stock_for
from ._lines import create_lines

STRIKE_LIMIT = 3
STRIKE_WINDOW = timedelta(hours=24)
LANGUAGES = ("it", "en")
DELIVERIES = ("standard", "express", "pickup")


@dataclass(frozen=True)
class Contact:
    email: str
    name: str
    phone: str = ""


@dataclass(frozen=True)
class Address:
    """The delivery address SNAPSHOT (plan-007 owns saved addresses). Blank for pickup."""

    recipient: str = ""
    street: str = ""
    cap: str = ""
    city: str = ""
    province: str = ""
    phone: str = ""
    notes: str = ""


@dataclass(frozen=True)
class PlaceOrderInput:
    items: tuple[QuoteItem, ...]
    contact: Contact
    address: Address
    delivery_method: str
    payment_option: str
    language: str
    checkout_key: str
    quote_fingerprint: str
    terms_version: str
    privacy_version: str
    placed_ip_key: str  # `apps.audit.context.ip_key(client ip)`: IPv4 whole, IPv6 /64, salted
    placed_session_hash: str
    user: User | None = None
    saved_address_id: int | None = None  # a saved account address; resolved inside the transaction
    coupon_code: str = ""  # from the session, never from the form (plan-011 K14)


@dataclass(frozen=True)
class Placed:
    """`raw_token` is the guest access token, shown ONCE (only its hash is stored); it is None
    on a replay of the same `checkout_key`."""

    order: Order
    raw_token: str | None
    replayed: bool = False


def _bad(field: str, text: str) -> ValidationFailed:
    return ValidationFailed(errors={field: [Msg(text)]})


def _clean(inp: PlaceOrderInput) -> tuple[str, Address]:
    """Normalised email and the address to store (blank for pickup)."""
    email = inp.contact.email.strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        raise _bad("email", gettext_noop("Enter a valid email address.")) from None
    if len(email) > 254 or email.endswith(ERASED_DOMAIN):
        raise _bad("email", gettext_noop("Enter a valid email address."))
    if not inp.contact.name.strip():
        raise _bad("name", gettext_noop("Enter your name."))
    a = inp.address if inp.delivery_method != "pickup" else Address()
    too_long = [
        field
        for field, value, limit in (
            ("name", inp.contact.name.strip(), 150),
            ("phone", inp.contact.phone.strip(), 30),
            ("recipient", a.recipient.strip(), 150),
            ("street", a.street.strip(), 150),
            ("city", a.city.strip(), 80),
            ("address_phone", a.phone.strip(), 30),
            ("terms_version", inp.terms_version, 20),
            ("privacy_version", inp.privacy_version, 20),
        )
        if len(value) > limit
    ]
    if too_long:
        raise ValidationFailed(
            errors={f: [Msg(gettext_noop("This text is too long."))] for f in too_long}
        )
    if inp.language not in LANGUAGES:
        raise _bad("language", gettext_noop("Unknown language."))
    if inp.delivery_method not in DELIVERIES:
        raise _bad("delivery_method", gettext_noop("Choose a delivery method."))
    if not inp.checkout_key or len(inp.checkout_key) > 64:
        raise _bad("checkout_key", gettext_noop("This form expired. Reload the page."))
    if inp.delivery_method == "pickup":
        return email, Address()
    if inp.saved_address_id is not None:
        # resolved and checked inside the transaction (`_saved_address`), after the locks
        return email, Address()
    _check_address(a)
    return email, a


def _check_address(a: Address) -> None:
    if not (
        a.street.strip()
        and a.city.strip()
        and a.cap.isascii()
        and a.cap.isdigit()
        and len(a.cap) == 5
    ):
        raise _bad("address", gettext_noop("Enter the delivery address."))
    if len(a.province.strip()) != 2:
        raise _bad("province", gettext_noop("Enter the province (two letters)."))


def _saved_address(inp: PlaceOrderInput) -> Address:
    """The account's saved address as the placement snapshot. A missing, foreign or anonymous
    id gives the same field error (S06: no oracle)."""
    snap = (
        address_snapshot(inp.user.pk, inp.saved_address_id)
        if inp.user is not None and inp.saved_address_id is not None
        else None
    )
    if snap is None:
        raise _bad("saved_address", gettext_noop("Enter the delivery address."))
    a = Address(
        recipient=snap.recipient,
        street=snap.street,
        cap=snap.cap,
        city=snap.city,
        province=snap.province,
        phone=snap.phone,
        notes=snap.notes,
    )
    _check_address(a)
    return a


def _advisory_locks(keys: Iterable[str], prefix: str = "ordlim:") -> None:
    """`pg_advisory_xact_lock(hashtext(prefix || key))` for every key, sorted (V18)."""
    with connection.cursor() as cur:
        for key in sorted(set(keys)):
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [prefix + key])


def lock_placement_keys(*, user_id: int | None = None, emails: Iterable[str] = ()) -> None:
    """Take the same advisory locks as `place_order` (`usr:<id>`, `mail:<email>`; lock-order step
    0, sorted) so another service (GDPR erasure) serialises with a placement. Call it first in
    the transaction; the emails are lower-cased here."""
    keys = [f"mail:{e.strip().lower()}" for e in emails if e and e.strip()]
    if user_id is not None:
        keys.append(f"usr:{user_id}")
    _advisory_locks(keys)


def _limit_keys(inp: PlaceOrderInput, email: str) -> list[str]:
    keys = [f"mail:{email}"]
    if inp.placed_ip_key:
        keys.append(f"ip:{inp.placed_ip_key}")
    if inp.placed_session_hash:
        keys.append(f"ses:{inp.placed_session_hash}")
    if inp.user is not None:
        keys.append(f"usr:{inp.user.pk}")
    return keys


def _replay(inp: PlaceOrderInput) -> Placed | None:
    """The same `checkout_key` again: the owner of the first order gets it back (without the
    token); anyone else is refused without learning that the order exists (O12)."""
    existing = Order.objects.filter(checkout_key=inp.checkout_key).first()
    if existing is None:
        return None
    if inp.user is not None:
        mine = existing.user_id == inp.user.pk
    else:
        mine = (
            existing.user_id is None
            and bool(inp.placed_session_hash)
            and existing.placed_session_hash == inp.placed_session_hash
        )
    if not mine:
        raise CheckoutKeyUsed(Msg(gettext_noop("This form was already used. Reload the page.")))
    return Placed(existing, None, replayed=True)


def _check_limits(inp: PlaceOrderInput, email: str, max_open: int) -> None:
    """Open unpaid orders per key (O5) and strikes (V18). The message is generic on purpose."""
    generic = LimitReached(
        Msg(gettext_noop("We cannot take a new order right now. Please try again later."))
    )
    counts = open_unpaid_counts(
        ip_key=inp.placed_ip_key,
        session_hash=inp.placed_session_hash,
        user_id=inp.user.pk if inp.user else None,
    )
    if any(n >= max_open for n in counts.values()):
        raise generic
    expired = Order.objects.filter(
        status=OrderStatus.EXPIRED, expired_at__gte=timezone.now() - STRIKE_WINDOW
    )
    strikes = []
    if inp.placed_ip_key:
        strikes.append(expired.filter(placed_ip_key=inp.placed_ip_key).count())
    if inp.user is not None:
        # a logged-in customer is judged by their own account only (an email is not proof)
        strikes.append(expired.filter(user_id=inp.user.pk, placed_while_logged_in=True).count())
    else:
        # a guest email counts only together with the same IP key or session (O5, V20): nobody
        # can lock a victim out by typing the victim's email from somewhere else
        same_source = Q()
        if inp.placed_ip_key:
            same_source |= Q(placed_ip_key=inp.placed_ip_key)
        if inp.placed_session_hash:
            same_source |= Q(placed_session_hash=inp.placed_session_hash)
        if same_source:
            strikes.append(expired.filter(same_source, email=email).count())
    if any(n >= STRIKE_LIMIT for n in strikes):
        raise generic


OPEN_C_STATUSES = (
    OrderStatus.NEW,
    OrderStatus.CONFIRMED,
    OrderStatus.SHIPPED,
    OrderStatus.READY_FOR_PICKUP,
)


def _check_pay_later_exposure(inp: PlaceOrderInput, total: Decimal, limit: Decimal) -> None:
    """Q3: one open C order per account, and its total within the pay-later limit. Runs under
    the `usr:` advisory lock, so two parallel placements cannot both pass."""
    if inp.payment_option != "C" or inp.user is None:
        return
    open_c = Order.objects.filter(
        user_id=inp.user.pk, payment_option="C", status__in=OPEN_C_STATUSES
    )
    owed = open_c.aggregate(s=Sum("total"))["s"] or Decimal("0")
    if open_c.exists() or owed + total > limit:
        raise LimitReached(
            Msg(gettext_noop("You already have an open pay-later order. Please wait for it."))
        )


def _customer_ref(inp: PlaceOrderInput, email: str) -> CustomerRef:
    """Identity for per-customer coupon rules: the account and its email, and the order email."""
    emails = [email]
    if inp.user is not None and inp.user.email:
        emails.insert(0, inp.user.email.strip().lower())
    return CustomerRef(
        user_id=inp.user.pk if inp.user is not None else None,
        emails=tuple(dict.fromkeys(e for e in emails if e)),
    )


def _refuse_quote(q: Quote) -> None:
    for ln in q.lines:
        if ln.error == SHORT_STOCK:
            raise ShortStockError(
                "Not enough free stock.", variant_id=ln.variant_id, available=ln.available or 0
            )
    codes = [ln.error for ln in q.lines if ln.error]
    codes += [c for c in (q.shipping_error, *q.order_errors) if c]
    if not q.lines:
        codes.append("empty")
    raise QuoteRefused(
        Msg(gettext_noop("These items cannot be ordered as asked.")), codes=tuple(codes)
    )


def place_order(inp: PlaceOrderInput) -> Placed:
    """Place one order. See the module docstring; every refusal rolls everything back."""
    email, address = _clean(inp)
    with transaction.atomic():
        _advisory_locks(_limit_keys(inp, email))  # step 0 (V18)
        _advisory_locks([inp.checkout_key], prefix="ck:")
        if inp.user is not None:
            # a placement racing an erasure or a deactivation (R11): read under the `usr:` lock
            live = User.objects.filter(pk=inp.user.pk).values("is_active", "erased_at").first()
            if live is None or not live["is_active"] or live["erased_at"] is not None:
                raise LimitReached(
                    Msg(
                        gettext_noop(
                            "We cannot take a new order right now. Please try again later."
                        )
                    )
                )
        if inp.payment_option in ("B", "C"):
            # a Payments save that turns Manual confirm off waits for us (or we see its result)
            share_settings()
        replay = _replay(inp)
        if replay is not None:
            return replay

        if inp.delivery_method != "pickup" and inp.saved_address_id is not None:
            address = _saved_address(inp)
        cap = address.cap if inp.delivery_method != "pickup" else ""
        ctx = build_context(
            inp.items,
            delivery_method=inp.delivery_method,
            cap=cap,
            payment_option=inp.payment_option,
            level=customer_level(inp.user),
            coupon_code=inp.coupon_code,
            customer=_customer_ref(inp, email),
        )
        q = quote(inp.items, ctx)
        if not check_fingerprint(inp.quote_fingerprint, q):
            if q.coupon_error and coupon_differs(inp.quote_fingerprint, q):  # K15, R5
                raise CouponRefused(code=q.coupon_error)  # the caller maps `code` to its text
            reason = offer_differs(inp.quote_fingerprint, q)  # OF14
            if reason is not None:
                raise OfferChanged(
                    Msg(gettext_noop("Prices or availability changed. Please check again.")),
                    reason=reason,
                )
            raise PriceChanged(
                Msg(gettext_noop("Prices or availability changed. Please check again."))
            )
        verdict = q.options.get(inp.payment_option)
        if verdict is None or isinstance(verdict, Denied):
            raise OptionNotAllowed(
                Msg(gettext_noop("This payment option is not available.")),
                reason=verdict.reason if isinstance(verdict, Denied) else "unknown_option",
            )
        if not q.ok:
            _refuse_quote(q)
        if q.total >= MAX_MONEY:
            raise QuoteRefused(Msg(gettext_noop("The order is too large.")), codes=("too_large",))

        s = shop_selectors.get_settings()
        _check_limits(inp, email, s.max_open_unpaid)
        _check_pay_later_exposure(inp, q.total, s.pay_later_limit)

        now = timezone.now()
        window = (
            timedelta(hours=s.c_expiry_hours)
            if inp.payment_option == "C"
            else timedelta(minutes=s.ab_expiry_minutes)
        )
        raw = tokens.new_raw_token()
        order = Order.objects.create(
            user=inp.user,
            email=email,
            name=inp.contact.name.strip(),
            phone=inp.contact.phone.strip(),
            language=inp.language,
            addr_recipient=address.recipient.strip(),
            addr_street=address.street.strip(),
            addr_cap=address.cap,
            addr_city=address.city.strip(),
            addr_province=address.province.strip().upper(),
            addr_phone=address.phone.strip(),
            addr_notes=address.notes.strip()[:300],
            delivery_method=inp.delivery_method,
            payment_option=inp.payment_option,
            subtotal=q.subtotal,
            savings=q.savings,
            coupon_code=q.coupon_code,
            coupon_discount=q.coupon_discount,
            shipping_fee=q.shipping_fee,
            total=q.total,
            deposit_amount=q.deposit if inp.payment_option == "B" else 0,
            access_token_hash=tokens.hash_token(raw),
            checkout_key=inp.checkout_key,
            terms_version=inp.terms_version,
            privacy_version=inp.privacy_version,
            expires_at=now + window,
            placed_ip_key=inp.placed_ip_key,
            placed_session_hash=inp.placed_session_hash,
            placed_while_logged_in=inp.user is not None,
        )
        create_lines(order, q.lines)
        stocks = stock_for(order)  # the ONE lock_stock call
        lines = list(order.lines.all())
        reservations.reserve(
            [reservations.LineQty(ln.pk, ln.variant_id, ln.qty) for ln in lines], stocks
        )
        for provider in pricing_providers.get_providers():
            provider.reserve(order, q)  # lock step 5: after stock; a coupon refusal rolls back
        add_event(
            order,
            "placed",
            to_status=OrderStatus.NEW,
            data={
                "option": inp.payment_option,
                "delivery": inp.delivery_method,
                "units": sum(ln.qty for ln in lines),
            },
        )
        log(inp.user, "order.placed", order, {"option": inp.payment_option})
        return Placed(order, raw)


__all__ = [
    "Address",
    "Contact",
    "PlaceOrderInput",
    "Placed",
    "lock_placement_keys",
    "place_order",
]
