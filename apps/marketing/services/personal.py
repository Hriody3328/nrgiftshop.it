"""Personal coupons (plan-011 K30, D8): one-use codes for one customer.

`create_personal_coupon` is the service plans 007 / 008 / 013 call; `send_sorry_coupon` is the
owner's "send a sorry coupon" action for an order (the portal button is C4's).
"""

import secrets
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.audit.models import ActivityLog
from apps.audit.services import log_activity
from apps.core.money import format_eur
from apps.core.privacy import ERASED_DOMAIN
from apps.notify.services import notify
from apps.orders.models import Order

from .. import identity
from ..errors import CouponNotFound, Msg, ValidationFailed
from ..models import AppliesTo, Coupon, CouponKind, CouponRecipient, CouponStatus
from ._common import audit, require_owner
from .coupons import CROCKFORD

MAX_VALID_DAYS = 365
SORRY_COOLDOWN = timedelta(minutes=10)  # a double click or two tabs must not mail two coupons
PREFIX = "NR-"
_TEXTS = {
    "it": "Il tuo codice personale: usalo al momento del pagamento.",
    "en": "Your personal code: use it at checkout.",
}


def _code() -> str:
    return PREFIX + "".join(secrets.choice(CROCKFORD) for _ in range(8))


def create_personal_coupon(
    *,
    actor: Any,
    recipient_user: Any = None,
    recipient_email: str = "",
    kind: str,
    value: Decimal | int | str = 0,
    valid_days: int,
    source: str,
    name: str = "",
) -> Coupon:
    """K30: code `NR-` + 8 Crockford characters, 1 use, 1 per customer, personal, valid from now
    for `valid_days`. Owner-only for now. `source` is a short tag ("sorry", "birthday", ...) kept
    in the PII-free name and the audit row."""
    require_owner(actor, "Creating a personal coupon")  # permission before input checks
    errors: dict[str, list[str]] = {}
    email = (recipient_email or "").strip()
    if recipient_user is None and not identity.email_key(email):
        errors["recipient"] = [Msg(gettext_noop("A personal coupon needs a recipient."))]
    if kind not in CouponKind.values:
        errors["kind"] = [Msg(gettext_noop("Choose a valid type."))]
    if not 1 <= int(valid_days) <= MAX_VALID_DAYS:
        errors["valid_days"] = [Msg(gettext_noop("Choose between 1 and 365 days."))]
    amount = Decimal("0.00") if kind == CouponKind.FREE_SHIPPING else Decimal(str(value))
    if kind == CouponKind.PERCENT and not Decimal("0.01") <= amount <= 100:
        errors["value"] = [Msg(gettext_noop("A percentage must be between 0.01 and 100."))]
    if kind == CouponKind.AMOUNT and not Decimal("0") < amount < 10**8:
        errors["value"] = [Msg(gettext_noop("The amount must be more than zero."))]
    if errors:
        raise ValidationFailed(errors=errors)
    now = timezone.now()
    with transaction.atomic():
        who = require_owner(actor, "Creating a personal coupon")
        coupon: Coupon | None = None
        for _ in range(10):
            try:
                with transaction.atomic():
                    coupon = Coupon.objects.create(
                        code=_code(),
                        name=(name or f"Personal ({source})")[:120],
                        text_it=_TEXTS["it"],
                        text_en=_TEXTS["en"],
                        status=CouponStatus.ACTIVE,
                        kind=kind,
                        value=amount.quantize(Decimal("0.01")),
                        starts_at=now,
                        ends_at=now + timedelta(days=int(valid_days)),
                        applies_to=AppliesTo.ALL,
                        max_uses=1,
                        max_uses_per_customer=1,
                        personal=True,
                        created_by=who if getattr(who, "pk", None) else None,
                        created_at=now,
                        updated_at=now,
                    )
                break
            except IntegrityError:
                continue
        if coupon is None:  # pragma: no cover - 32^8 codes
            raise RuntimeError("could not allocate a personal coupon code")
        rows: list[CouponRecipient] = []
        seen: set[str] = set()
        if recipient_user is not None:
            key = identity.email_key(recipient_user.email)
            rows.append(CouponRecipient(coupon=coupon, user_id=recipient_user.pk, email_key=key))
            seen.add(key)
        typed = identity.email_key(email)
        if typed and typed not in seen:
            rows.append(CouponRecipient(coupon=coupon, email_key=typed))
        CouponRecipient.objects.bulk_create(rows)
        audit(
            who,
            "marketing.coupon.personal_created",
            coupon,
            source=source,
            kind=kind,
            recipients=len(rows),
        )
        return coupon


def send_sorry_coupon(
    order_id: int, *, actor: Any, kind: str, value: Decimal | int | str = 0, valid_days: int = 60
) -> Coupon:
    """D8: a personal coupon for the order's customer, mailed in the order's language. The
    recipient is the order's active, non-erased account, else the order email; an erased address
    is refused. The notification is queued in the same transaction."""
    with transaction.atomic():
        require_owner(actor, "Sending a sorry coupon")
        try:
            order = (
                Order.objects.select_related("user")
                .select_for_update(of=("self",))
                .get(pk=order_id)
            )
        except Order.DoesNotExist:
            raise CouponNotFound() from None
        # The Order row lock above serialises two clicks; the first one's activity row is the proof.
        if ActivityLog.objects.filter(
            action="marketing.coupon.sorry_sent",
            object_type="orders.order",
            object_id=str(order.pk),
            at__gte=timezone.now() - SORRY_COOLDOWN,
        ).exists():
            raise ValidationFailed(
                errors={
                    "order": [
                        Msg(
                            gettext_noop(
                                "A sorry coupon for this order was just sent. "
                                "Wait a few minutes before sending another."
                            )
                        )
                    ]
                }
            )
        user = order.user
        usable_user = (
            user if user is not None and user.is_active and user.erased_at is None else None
        )
        email = (order.email or "").strip()
        if usable_user is None and (not email or email.lower().endswith(ERASED_DOMAIN)):
            raise ValidationFailed(
                errors={"recipient": [Msg(gettext_noop("This customer cannot receive a coupon."))]}
            )
        coupon = create_personal_coupon(
            actor=actor,
            recipient_user=usable_user,
            recipient_email=email if not email.lower().endswith(ERASED_DOMAIN) else "",
            kind=kind,
            value=value,
            valid_days=valid_days,
            source="sorry",
            name=f"Sorry {order.number}",
        )
        language = order.language if order.language in ("it", "en") else "it"
        notify(
            template="coupon_personal",
            user=usable_user,
            to_address="" if usable_user is not None else email,
            context=_mail_context(coupon, order),
            language=language,
            dedupe_key=f"coupon-{coupon.pk}-sent",
        )
        log_activity(
            "marketing.coupon.sorry_sent",
            actor=None if actor is None else _actor_user(actor),
            object_type="orders.order",
            object_id=order.pk,
            data={"coupon_id": coupon.pk, "kind": kind, "valid_days": int(valid_days)},
        )
        return coupon


def _actor_user(actor: Any) -> Any:
    from apps.accounts.actors import SYSTEM

    return None if actor is SYSTEM else actor


def _mail_context(coupon: Coupon, order: Order) -> dict[str, Any]:
    """JSON-safe context for the `coupon_personal` templates (no email, no name beyond the
    order's customer name for the greeting)."""
    ends = timezone.localtime(coupon.ends_at) if coupon.ends_at else None
    return {
        "name": order.name or (order.user.full_name if order.user else ""),
        "number": order.number,
        "code": coupon.code,
        "kind": coupon.kind,
        "percent": format(coupon.value.normalize(), "f")
        if coupon.kind == CouponKind.PERCENT
        else "",
        "amount": format_eur(coupon.value) if coupon.kind == CouponKind.AMOUNT else "",
        "valid_until": ends.strftime("%d/%m/%Y") if ends else "",
    }
