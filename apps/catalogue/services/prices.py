"""The ONLY place that changes a price (S1): row lock, owner-or-SYSTEM check, old -> new log."""

import re
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils.translation import gettext_noop

from apps.core.money import quantize_money

from ..errors import ValidationFailed
from ..models import Variant
from ._common import Actor, log, require_owner

PRICE_CHANGED = "catalogue.price_changed"


_ONE_DOT_THREE_DIGITS = re.compile(r"\d*\.\d{3}")
MAX_DIGITS_BEFORE_POINT = 8  # numeric(10, 2)


def parse_money(text: str) -> Decimal:
    """Accept `49,90`, `49.90` and `1.240,50`. Raises ValidationFailed.

    `1.240` (one dot, three digits, no comma) is refused: an Italian reader means 1240 and
    an English one 1.24, so the owner must write the decimals with a comma.
    """
    cleaned = text.strip().replace("€", "").replace(" ", "")
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif _ONE_DOT_THREE_DIGITS.fullmatch(cleaned) and cleaned.count(".") == 1:
        raise ValidationFailed(
            errors={"price": [gettext_noop("Write decimals with a comma, like 1240,00.")]}
        )
    invalid = ValidationFailed(errors={"price": [gettext_noop("Enter a valid amount.")]})
    try:
        value = Decimal(cleaned)
        if not value.is_finite():
            raise invalid
        if value.adjusted() >= MAX_DIGITS_BEFORE_POINT:
            raise ValidationFailed(errors={"price": [gettext_noop("This amount is too large.")]})
        return quantize_money(value)
    except InvalidOperation as exc:
        raise invalid from exc


def _money_or_none(value: Decimal | int | str | None) -> Decimal | None:
    return None if value is None else quantize_money(value)


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def check_price_pair(price: Decimal | None, compare_at: Decimal | None, *, active: bool) -> None:
    errors: dict[str, list[str]] = {}
    if price is not None and price <= 0:
        errors["price"] = [gettext_noop("The price must be greater than zero.")]
    if active and price is None:
        errors["price"] = [gettext_noop("An active variant needs a price.")]
    if compare_at is not None and (price is None or compare_at <= price):
        errors["compare_at_price"] = [gettext_noop("The old price must be higher than the price.")]
    if errors:
        raise ValidationFailed(gettext_noop("Invalid price."), errors=errors)


@transaction.atomic
def set_variant_price(
    variant: Variant,
    price: Decimal | int | str | None,
    compare_at: Decimal | int | str | None,
    *,
    actor: Actor | None,
    bulk: bool = False,
) -> Variant:
    """Set price and compare-at price (None clears). Owner or SYSTEM only; logs old -> new."""
    require_owner(actor, "Changing a price")
    locked = Variant.objects.select_for_update().get(pk=variant.pk)
    new_price, new_compare = _money_or_none(price), _money_or_none(compare_at)
    check_price_pair(new_price, new_compare, active=locked.active)
    old = (locked.price, locked.compare_at_price)
    if old != (new_price, new_compare):
        locked.price, locked.compare_at_price = new_price, new_compare
        locked.save(update_fields=["price", "compare_at_price", "updated_at"])
        log(
            actor,  # type: ignore[arg-type]
            PRICE_CHANGED,
            object_id=locked.product_id,
            data={
                "variant_id": locked.pk,
                "sku": locked.sku,
                "old": _text(old[0]),
                "new": _text(new_price),
                "compare_at_old": _text(old[1]),
                "compare_at_new": _text(new_compare),
                "bulk": bulk,
            },
        )
    variant.price, variant.compare_at_price = locked.price, locked.compare_at_price
    variant.updated_at = locked.updated_at
    return locked
