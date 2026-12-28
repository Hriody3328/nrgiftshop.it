"""The ONLY place that changes a price (S1): row lock, owner-or-SYSTEM check, old -> new log."""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils.translation import gettext_noop

from apps.core.money import quantize_money

from ..errors import ValidationFailed
from ..models import Variant
from ._common import Actor, log, require_owner

PRICE_CHANGED = "catalogue.price_changed"

PRICE_SOURCES = ("product", "purchase", "bulk", "stock_card", "copy", "system")


@dataclass(frozen=True)
class PriceSource:
    """Where a price change came from (plan-029): logged with the change, shown in the history.
    Only a purchase points at a document: its id and the number people see. Catalogue knows
    nothing about purchases, it stores what the caller gives."""

    kind: str
    ref_id: int | None = None
    ref: str = ""

    def __post_init__(self) -> None:
        if self.kind not in PRICE_SOURCES:
            raise ValueError(f"Unknown price source: {self.kind!r}")
        has_ref = self.ref_id is not None and bool(self.ref)
        no_ref = self.ref_id is None and not self.ref
        if not (has_ref if self.kind == "purchase" else no_ref):
            raise ValueError("A purchase source needs its id and number, any other source has none")

    def as_data(self) -> dict[str, int | str | None]:
        return {"kind": self.kind, "ref_id": self.ref_id, "ref": self.ref}


FROM_PRODUCT = PriceSource("product")
FROM_BULK = PriceSource("bulk")
FROM_STOCK_CARD = PriceSource("stock_card")
FROM_COPY = PriceSource("copy")
FROM_SYSTEM = PriceSource("system")


# "1,240" or "1.240": English readers mean 1240 / 1.24, Italian ones 1.24 / 1240. Refused.
_AMBIGUOUS = re.compile(r"\d{1,3}[.,]\d{3}")
_COMMA_THOUSANDS = re.compile(r"\d{1,3}(,\d{3}){2,}")  # 1,240,500
MAX_DIGITS_BEFORE_POINT = 8  # numeric(10, 2)
MAX_AMOUNT = Decimal(10) ** MAX_DIGITS_BEFORE_POINT  # 100000000: the first amount that does not fit
_DIGITS_AND_MARKS = re.compile(r"[0-9.,]+")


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
    sign = ""
    if cleaned[:1] in ("+", "-"):  # the sign never changes how the digits are read
        sign, cleaned = cleaned[0], cleaned[1:]
    invalid = ValidationFailed(errors={"price": [gettext_noop("Enter a valid amount.")]})
    if not _DIGITS_AND_MARKS.fullmatch(cleaned):  # also refuses exponents like 1e3
        raise invalid
    if "," in cleaned and "." in cleaned:
        decimal_mark = "." if cleaned.rfind(".") > cleaned.rfind(",") else ","
        thousands = "," if decimal_mark == "." else "."
        grouped = re.compile(
            rf"\d{{1,3}}(?:{re.escape(thousands)}\d{{3}})+{re.escape(decimal_mark)}\d+"
        )
        if not grouped.fullmatch(cleaned):  # 1.2,3 and 12,34.56 are typing mistakes
            raise invalid
        cleaned = cleaned.replace(thousands, "").replace(decimal_mark, ".")
    elif _AMBIGUOUS.fullmatch(cleaned):
        raise ValidationFailed(
            errors={"price": [gettext_noop("Write decimals with a point, like 1240.00.")]}
        )
    elif _COMMA_THOUSANDS.fullmatch(cleaned):
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        value = Decimal(sign + cleaned)
    except InvalidOperation as exc:
        raise invalid from exc
    if not value.is_finite():
        raise invalid
    try:
        value = quantize_money(value)  # round first: 99999999.995 becomes 100000000.00
    except InvalidOperation as exc:  # too many digits to even round
        raise ValidationFailed(
            errors={"price": [gettext_noop("This amount is too large.")]}
        ) from exc
    if abs(value) >= MAX_AMOUNT:
        raise ValidationFailed(errors={"price": [gettext_noop("This amount is too large.")]})
    return value


def _money_or_none(value: Decimal | int | str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        return quantize_money(value)
    except InvalidOperation as exc:  # NaN, infinity, or too many digits to round
        raise ValidationFailed(
            gettext_noop("Invalid price."),
            errors={"price": [gettext_noop("Enter a valid amount.")]},
        ) from exc


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def check_price_pair(price: Decimal | None, compare_at: Decimal | None, *, active: bool) -> None:
    errors: dict[str, list[str]] = {}
    # Every caller is covered here, not only the portal form: no NaN / infinity, nothing that
    # would overflow numeric(10, 2) and surface as a database error.
    for field, amount in (("price", price), ("compare_at_price", compare_at)):
        if amount is not None and (not amount.is_finite() or abs(amount) >= MAX_AMOUNT):
            errors[field] = [gettext_noop("This amount is too large.")]
    if errors:
        raise ValidationFailed(gettext_noop("Invalid price."), errors=errors)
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
    source: PriceSource,
    bulk: bool = False,
) -> Variant:
    """Set price and compare-at price (None clears). Owner or SYSTEM only; logs old -> new and
    the `source` (required: a new caller must say where its change comes from)."""
    require_owner(actor, "Changing a price")
    locked = Variant.objects.select_for_update(no_key=True).get(pk=variant.pk)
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
                "source": source.as_data(),
            },
        )
    variant.price, variant.compare_at_price = locked.price, locked.compare_at_price
    variant.updated_at = locked.updated_at
    return locked
