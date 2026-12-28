"""Bulk actions: activate / deactivate, and the owner-only two-step price change."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from django.core import signing
from django.db import transaction
from django.utils.translation import gettext, gettext_noop

from apps.core.money import quantize_money

from ..errors import (
    CatalogueError,
    PriceChangedError,
    PriceTokenError,
    TooManyIdsError,
    ValidationFailed,
)
from ..models import Product, Variant
from . import prices, products
from ._common import Actor, require_actor, require_owner

MAX_BULK = 200
TOKEN_SALT = "catalogue.bulk_price"  # noqa: S105
TOKEN_MAX_AGE = 15 * 60
MODES = ("set", "pct", "amount")
MAX_PRICE = Decimal(10) ** 8  # numeric(10, 2) holds up to 99,999,999.99


def _cap(ids: Sequence[int]) -> list[int]:
    unique = list(dict.fromkeys(ids))
    if not unique:
        raise ValidationFailed(errors={"ids": [gettext_noop("Select at least one product.")]})
    if len(unique) > MAX_BULK:
        raise TooManyIdsError(f"At most {MAX_BULK} products at once.")
    return unique


@dataclass
class BulkResult:
    done: list[int] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)


def bulk_set_active(product_ids: Sequence[int], active: bool, *, actor: Actor | None) -> BulkResult:
    """Each product on its own savepoint: a product breaking a rule is skipped with its reason."""
    require_actor(actor)
    ids = _cap(product_ids)
    found = {p.pk: p for p in Product.objects.filter(pk__in=ids)}
    result = BulkResult()
    for pk in ids:
        product = found.get(pk)
        if product is None:
            result.skipped.append((pk, gettext("Not found.")))
            continue
        try:
            with transaction.atomic():
                products.set_product_active(product, active, actor=actor)
            result.done.append(pk)
        except CatalogueError as exc:
            result.skipped.append((pk, " ".join(gettext(r) for r in exc.reasons) or str(exc)))
    return result


# --- price change -------------------------------------------------------


@dataclass
class PriceRow:
    variant_id: int
    product_id: int
    sku: str
    product_name: str
    old_price: Decimal | None
    old_compare_at: Decimal | None
    new_price: Decimal | None
    new_compare_at: Decimal | None
    problem: str = ""


@dataclass
class PricePreview:
    rows: list[PriceRow]
    skipped: list[str]  # SKUs without a price (percent / amount cannot apply)
    token: str | None  # None when any row has a problem

    @property
    def has_conflicts(self) -> bool:
        return any(r.problem for r in self.rows)


def _new_values(
    price: Decimal | None, compare: Decimal | None, mode: str, value: Decimal, clear: bool
) -> tuple[Decimal | None, Decimal | None, str]:
    if mode == "set":
        new = value
    elif price is None:
        return None, compare, gettext_noop("No price to change.")
    elif mode == "pct":
        new = price * (Decimal(100) + value) / Decimal(100)
    else:
        new = price + value
    new = quantize_money(new)
    new_compare = None if clear else compare
    if new <= 0:
        return new, new_compare, gettext_noop("The new price must be above zero.")
    if new >= MAX_PRICE:
        return new, new_compare, gettext_noop("The new price is too large.")
    if new_compare is not None and new_compare <= new:
        return new, new_compare, gettext_noop("The old price must stay above the new price.")
    return new, new_compare, ""


def _check_mode(mode: str, value: Decimal) -> None:
    if mode not in MODES:
        raise ValidationFailed(errors={"mode": [gettext_noop("Unknown mode.")]})
    if not value.is_finite():
        raise ValidationFailed(errors={"value": [gettext_noop("Enter a valid number.")]})
    if abs(value) >= MAX_PRICE:
        raise ValidationFailed(errors={"value": [gettext_noop("This amount is too large.")]})


def preview_price_change(
    product_ids: Sequence[int],
    *,
    mode: str,
    value: Decimal | str,
    clear_compare_at: bool = False,
    actor: Actor | None,
) -> PricePreview:
    """Compute old -> new for every variant; a signed token (15 min) binds ids, mode, value and
    the current prices, so `apply_price_change` can refuse if anything moved."""
    require_owner(actor, "Changing prices")
    ids = _cap(product_ids)
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValidationFailed(errors={"value": [gettext_noop("Enter a valid number.")]}) from exc
    _check_mode(mode, amount)
    variants = Variant.objects.filter(product_id__in=ids).select_related("product").order_by("id")
    rows: list[PriceRow] = []
    skipped: list[str] = []
    for v in variants:
        new, new_compare, problem = _new_values(
            v.price, v.compare_at_price, mode, amount, clear_compare_at
        )
        if problem == "No price to change.":
            skipped.append(v.sku)
            continue
        rows.append(
            PriceRow(
                v.pk,
                v.product_id,
                v.sku,
                v.product.name_it,
                v.price,
                v.compare_at_price,
                new,
                new_compare,
                problem,
            )
        )
    token = None
    if rows and not any(r.problem for r in rows):
        token = signing.dumps(
            {
                "mode": mode,
                "value": str(amount),
                "clear": clear_compare_at,
                "v": [[r.variant_id, _s(r.old_price), _s(r.old_compare_at)] for r in rows],
            },
            salt=TOKEN_SALT,
            compress=True,
        )
    return PricePreview(rows=rows, skipped=skipped, token=token)


def _s(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _d(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _load_token(token: str) -> dict[str, Any]:
    try:
        data = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.SignatureExpired as exc:
        raise PriceTokenError(gettext_noop("The preview expired; preview again.")) from exc
    except signing.BadSignature as exc:
        raise PriceTokenError(gettext_noop("Invalid preview token.")) from exc
    if not isinstance(data, dict):
        raise PriceTokenError(gettext_noop("Invalid preview token."))
    return data


@transaction.atomic
def apply_price_change(token: str, *, actor: Actor | None) -> int:
    """All or nothing. Locks every variant, refuses (PriceChangedError) if any price differs
    from the previewed one, then applies through `set_variant_price`. Returns rows changed."""
    require_owner(actor, "Changing prices")
    data = _load_token(token)
    wanted = {int(vid): (_d(p), _d(c)) for vid, p, c in data["v"]}
    locked = list(
        Variant.objects.select_for_update(no_key=True).filter(pk__in=wanted).order_by("pk")
    )
    if len(locked) != len(wanted) or any(
        (v.price, v.compare_at_price) != wanted[v.pk] for v in locked
    ):
        raise PriceChangedError(gettext_noop("Prices changed since the preview; preview again."))
    amount = Decimal(data["value"])
    changed = 0
    for v in locked:
        new, new_compare, problem = _new_values(
            v.price, v.compare_at_price, data["mode"], amount, bool(data["clear"])
        )
        if problem:
            raise ValidationFailed(problem)
        if (new, new_compare) != (v.price, v.compare_at_price):
            prices.set_variant_price(
                v, new, new_compare, actor=actor, source=prices.FROM_BULK, bulk=True
            )
            changed += 1
    return changed
