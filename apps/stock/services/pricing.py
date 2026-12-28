"""Selling-price updates from the stock pages, owner only (M5): the one-tap price of the rate
panel (F10) and the "Sale" prices typed on the purchase form (owner 2026-12-20).

The Variant row is locked with `select_for_update(no_key=True)` and no stock lock is taken, so
this never meets the stock lock order (a price code path never holds VariantStock rows). The
purchase form's prices are therefore applied AFTER the purchase transaction, one variant per
transaction, never inside it.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import DatabaseError, transaction
from django.utils.translation import gettext_noop

from apps.catalogue.errors import ValidationFailed as CatalogueInvalid
from apps.catalogue.models import Variant
from apps.catalogue.services.prices import (
    FROM_STOCK_CARD,
    PriceSource,
    check_price_pair,
    set_variant_price,
)

from ..errors import NothingChangedError, PermissionDeniedError, StaleEditError, ValidationFailed
from ._common import Actor, fresh_actor, require_owner

_WHAT = "Changing a price"


def apply_suggested_price(
    variant_id: int, *, actor: Actor | None, price: Decimal, expected_price: Decimal | None
) -> Variant:
    """Set the variant's price. `expected_price` (what the panel showed) that differs from the
    locked price is a StaleEditError; a price the catalogue refuses (zero, or a compare-at price
    that is not above it) is a ValidationFailed on `price`; the same price is a
    NothingChangedError. Catalogue logs `price_changed`."""
    require_owner(actor, _WHAT)
    if isinstance(price, float) or not isinstance(price, Decimal):
        raise TypeError("price must be a Decimal")
    with transaction.atomic():
        locked = Variant.objects.select_for_update(no_key=True).get(pk=variant_id)
        who = fresh_actor(actor, owner_only=True, what=_WHAT)
        if locked.price != expected_price:
            raise StaleEditError(gettext_noop("The price changed since you opened this."))
        if locked.price == price:
            raise NothingChangedError(gettext_noop("Nothing changed."))
        try:
            return set_variant_price(
                locked, price, locked.compare_at_price, actor=who, source=FROM_STOCK_CARD
            )
        except CatalogueInvalid as exc:
            errors = dict(exc.errors)
            if "compare_at_price" in errors:
                errors["price"] = [
                    gettext_noop("The old price is in the way: edit it on the product page.")
                ]
            raise ValidationFailed(errors=errors or {"price": list(exc.reasons)}) from exc


# ---- the "Sale" prices of the purchase form ------------------------------------------------------

_COMPARE_IN_THE_WAY = gettext_noop("The old price is in the way: edit it on the product page.")


@dataclass(frozen=True)
class SalePrice:
    """A selling price typed on the purchase form. `expected` is the price the form showed when
    the line was drawn (None: the variant had no price)."""

    variant_id: int
    price: Decimal
    expected: Decimal | None


@dataclass
class SalePriceResult:
    changed: list[int] = field(default_factory=list)  # variant ids now at the new price
    already: list[int] = field(default_factory=list)  # were at the new price already: untouched
    stale: list[int] = field(default_factory=list)  # changed by someone else since: left alone
    refused: dict[int, list[str]] = field(default_factory=dict)  # catalogue rules, gone variants

    @property
    def priced(self) -> set[int]:
        """Variants now at the price the form asked for."""
        return {*self.changed, *self.already}


def _pair_errors(price: Decimal, compare_at: Decimal | None, active: bool) -> list[str]:
    try:
        check_price_pair(price, compare_at, active=active)
    except CatalogueInvalid as exc:
        errors = dict(exc.errors)
        if "compare_at_price" in errors:
            return [_COMPARE_IN_THE_WAY]
        return [m for msgs in errors.values() for m in msgs] or list(exc.reasons)
    return []


def check_sale_prices(items: Iterable[SalePrice], *, actor: Actor | None) -> dict[int, list[str]]:
    """Read-only check BEFORE the purchase is saved, so a price the catalogue would refuse
    (zero, too large, not below the old compare-at price) stops the whole form: errors per
    variant id (untranslated msgids). A variant that does not exist is left to the purchase."""
    require_owner(actor, _WHAT)
    wanted = list(items)
    rows = {
        r["pk"]: r
        for r in Variant.objects.filter(pk__in=[i.variant_id for i in wanted]).values(
            "pk", "active", "compare_at_price"
        )
    }
    errors: dict[int, list[str]] = {}
    for item in wanted:
        row = rows.get(item.variant_id)
        if row is None:
            continue
        found = _pair_errors(item.price, row["compare_at_price"], row["active"])
        if found:
            errors[item.variant_id] = found
    return errors


def apply_sale_prices(
    items: Iterable[SalePrice], *, actor: Actor | None, purchase_id: int, purchase_number: str
) -> SalePriceResult:
    """Set the selling prices typed on a purchase form that was just saved. Each variant in its
    own short transaction (Variant row lock only). A variant already at the new price is
    skipped (a replayed post); one whose price moved since the form showed it is left alone and
    reported as stale; a price the catalogue refuses is reported, never half applied. The
    catalogue logs `price_changed` with the old and new price and this purchase as the source.

    The purchase is saved already, so a failure part way never raises: the prices set so far
    stay set and the rest are reported in `refused` (an owner demoted meanwhile stops the loop)."""
    require_owner(actor, _WHAT)
    wanted = list(items)
    for item in wanted:
        if isinstance(item.price, float) or not isinstance(item.price, Decimal):
            raise TypeError("price must be a Decimal")
    source = PriceSource("purchase", purchase_id, purchase_number)
    result = SalePriceResult()
    for index, item in enumerate(wanted):
        try:
            _apply_one(item, actor, source, result)
        except PermissionDeniedError as exc:
            for rest in wanted[index:]:
                result.refused[rest.variant_id] = list(exc.reasons)
            break
        except DatabaseError:
            result.refused[item.variant_id] = [gettext_noop("Something went wrong.")]
    return result


def _apply_one(
    item: SalePrice, actor: Actor | None, source: PriceSource, result: SalePriceResult
) -> None:
    with transaction.atomic():
        locked = Variant.objects.select_for_update(no_key=True).filter(pk=item.variant_id).first()
        if locked is None:
            result.refused[item.variant_id] = [gettext_noop("This product no longer exists.")]
            return
        who = fresh_actor(actor, owner_only=True, what=_WHAT)
        if locked.price == item.price:
            result.already.append(item.variant_id)
            return
        if locked.price != item.expected:
            result.stale.append(item.variant_id)
            return
        found = _pair_errors(item.price, locked.compare_at_price, locked.active)
        if found:
            result.refused[item.variant_id] = found
            return
        set_variant_price(locked, item.price, locked.compare_at_price, actor=who, source=source)
        result.changed.append(item.variant_id)
