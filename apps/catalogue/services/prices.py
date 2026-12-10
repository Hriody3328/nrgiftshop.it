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


# "1,240" or "1.240": English readers mean 1240 / 1.24, Italian ones 1.24 / 1240. Refused.
_AMBIGUOUS = re.compile(r"\d{1,3}[.,]\d{3}")
_COMMA_THOUSANDS = re.compile(r"\d{1,3}(,\d{3}){2,}")  # 1,240,500
MAX_DIGITS_BEFORE_POINT = 8  # numeric(10, 2)


def parse_money(text: str) -> Decimal:
    """Read an amount the owner typed. Amounts are shown in English (`1,240.50`), and the
    Italian way still works, because that is how many people here type:

    `49.90`, `1240.50`, `1,240.50`, `1,240,500` -> English
    `49,90`, `1.240,50`                        -> Italian (comma = decimals)

    With both marks, the last one is the decimal mark. `1,240` and `1.240` (one mark and three
    digits after it) are refused: they mean 1240 to one reader and 1.24 to another.
    Raises ValidationFailed.
    """
    cleaned = text.strip().replace("€", "").replace(" ", "").replace("\u00a0", "")
    if "," in cleaned and "." in cleaned:
        decimal_mark = "." if cleaned.rfind(".") > cleaned.rfind(",") else ","
        thousands = "," if decimal_mark == "." else "."
        cleaned = cleaned.replace(thousands, "").replace(decimal_mark, ".")
    elif _AMBIGUOUS.fullmatch(cleaned):
        raise ValidationFailed(
            errors={"price": [gettext_noop("Write decimals with a point, like 1240.00.")]}
        )
    elif _COMMA_THOUSANDS.fullmatch(cleaned):
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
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
