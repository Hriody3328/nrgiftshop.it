"""One-tap price update from the rate panel (F10), owner only (M5).

The Variant row is locked with `select_for_update(no_key=True)` and no stock lock is taken, so
this never meets the stock lock order (a price code path never holds VariantStock rows).
"""

from decimal import Decimal

from django.db import transaction
from django.utils.translation import gettext_noop

from apps.catalogue.errors import ValidationFailed as CatalogueInvalid
from apps.catalogue.models import Variant
from apps.catalogue.services.prices import set_variant_price

from ..errors import NothingChangedError, StaleEditError, ValidationFailed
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
            return set_variant_price(locked, price, locked.compare_at_price, actor=who)
        except CatalogueInvalid as exc:
            errors = dict(exc.errors)
            if "compare_at_price" in errors:
                errors["price"] = [
                    gettext_noop("The old price is in the way: edit it on the product page.")
                ]
            raise ValidationFailed(errors=errors or {"price": list(exc.reasons)}) from exc
