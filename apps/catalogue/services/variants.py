"""Variants: the things that are sold. Exactly one default per product is maintained here."""

import itertools
import math
import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, RestrictedError
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from apps.core.money import quantize_money

from .. import hooks
from ..errors import (
    ActivationError,
    ConflictError,
    InUseError,
    LimitError,
    StaleEditError,
    ValidationFailed,
)
from ..models import SKU_REGEX, OptionValue, Product, ProductImage, ProductOption, Variant
from . import prices
from ._common import Actor, is_owner, lock_product, log, require_actor, require_owner

_UNSET: Any = object()
_PLAIN_FIELDS = ("sku", "weight_g", "image", "low_stock_threshold", "value1", "value2")
_PRICE_FIELDS = ("price", "compare_at_price")
MAX_VARIANTS = 100


def next_sku(product: Product) -> str:
    """`NR-00012`, then `NR-00012-2`, `-3`, ... (first free)."""
    base = f"NR-{product.pk:05d}"
    taken = set(Variant.objects.filter(sku__startswith=base).values_list("sku", flat=True))
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def clean_sku(sku: str, *, exclude_pk: int | None = None) -> str:
    sku = sku.strip().upper()
    if not re.fullmatch(SKU_REGEX, sku):
        raise ValidationFailed(
            errors={"sku": [gettext_noop("Use 3-32 letters, digits or dashes.")]}
        )
    if Variant.objects.filter(sku=sku).exclude(pk__in=[exclude_pk] if exclude_pk else []).exists():
        raise ValidationFailed(errors={"sku": [gettext_noop("This SKU is already used.")]})
    return sku


def _check_room(product_id: int, extra: int = 1) -> None:
    if Variant.objects.filter(product_id=product_id).count() + extra > MAX_VARIANTS:
        raise LimitError(
            gettext_noop("A product has at most 100 variants."),
            reasons=[gettext_noop("Variant limit reached.")],
        )


def _check_numbers(weight_g: int, low_stock_threshold: int) -> None:
    errors: dict[str, list[str]] = {}
    if weight_g < 0:
        errors["weight_g"] = [gettext_noop("Weight cannot be negative.")]
    if low_stock_threshold < 0:
        errors["low_stock_threshold"] = [gettext_noop("Threshold cannot be negative.")]
    if errors:
        raise ValidationFailed(errors=errors)


def check_values(product_id: int, value1: OptionValue | None, value2: OptionValue | None) -> None:
    """Values must belong to this product's options, at the right position, set exactly when
    that option exists (the DB cannot express this)."""
    options = {o.position: o for o in ProductOption.objects.filter(product_id=product_id)}
    for position, value in ((1, value1), (2, value2)):
        option = options.get(position)
        if option is None and value is not None:
            raise ValidationFailed(
                errors={f"value{position}": [gettext_noop("This product has no such option.")]}
            )
        if option is not None and value is None:
            raise ValidationFailed(
                errors={
                    f"value{position}": [
                        gettext("Choose a value for %(option)s.") % {"option": option.name_it}
                    ]
                }
            )
        if option is not None and value is not None and value.option_id != option.pk:
            raise ValidationFailed(
                errors={f"value{position}": [gettext_noop("Value of another option.")]}
            )


def _check_image(product_id: int, image: ProductImage | None) -> None:
    if image is not None and image.product_id != product_id:
        raise ValidationFailed(errors={"image": [gettext_noop("Image of another product.")]})


def _check_combination(
    product_id: int, value1: OptionValue | None, value2: OptionValue | None, exclude_pk: int | None
) -> None:
    clash = Variant.objects.filter(
        product_id=product_id,
        value1_id=value1.pk if value1 else None,
        value2_id=value2.pk if value2 else None,
    ).exclude(pk__in=[exclude_pk] if exclude_pk else [])
    if clash.exists():
        raise ConflictError(
            gettext_noop("This combination already exists."),
            reasons=[gettext_noop("Duplicate combination.")],
        )


@transaction.atomic
def add_variant(
    product: Product,
    *,
    actor: Actor | None,
    source: prices.PriceSource,
    value1: OptionValue | None = None,
    value2: OptionValue | None = None,
    sku: str = "",
    weight_g: int = 0,
    image: ProductImage | None = None,
    low_stock_threshold: int = 3,
    active: bool = False,
    price: Decimal | int | str | None = None,
    compare_at_price: Decimal | int | str | None = None,
    is_default: bool = False,
) -> Variant:
    """New variant. Starts inactive and priceless; only the owner (or SYSTEM) may give a price,
    and only a priced variant can be active. The first variant of a product is the default."""
    require_actor(actor)
    has_price = price is not None or compare_at_price is not None
    if has_price:
        require_owner(actor, "Setting a price")
    if active and price is None:
        raise ValidationFailed(errors={"price": [gettext_noop("An active variant needs a price.")]})
    _check_numbers(weight_g, low_stock_threshold)
    locked = lock_product(product.pk)
    _check_room(locked.pk)
    check_values(locked.pk, value1, value2)
    _check_image(locked.pk, image)
    _check_combination(locked.pk, value1, value2, None)
    final_sku = clean_sku(sku) if sku else next_sku(locked)
    first = not Variant.objects.filter(product=locked).exists()
    try:
        with transaction.atomic():  # savepoint: a lost race must not poison the outer one
            variant = Variant.objects.create(
                product=locked,
                sku=final_sku,
                value1=value1,
                value2=value2,
                weight_g=weight_g,
                image=image,
                low_stock_threshold=low_stock_threshold,
                is_default=first,
            )
    except IntegrityError as exc:
        if Variant.objects.filter(sku=final_sku).exists():
            raise ValidationFailed(
                errors={"sku": [gettext_noop("This SKU is already used.")]}
            ) from exc
        raise ConflictError(
            gettext_noop("This combination already exists."),
            reasons=[gettext_noop("Duplicate combination.")],
        ) from exc
    hooks.fire_variant_created(variant)
    log(actor, "catalogue.variant_created", object_id=locked.pk, data=_ids(variant))  # type: ignore[arg-type]
    if has_price:
        prices.set_variant_price(variant, price, compare_at_price, actor=actor, source=source)
    if active:
        _set_active(variant, True, actor)
    if is_default and not first:
        set_default_variant(variant, actor=actor)
    variant.refresh_from_db()
    return variant


def _ids(variant: Variant) -> dict[str, Any]:
    return {"variant_id": variant.pk, "sku": variant.sku}


def _set_active(variant: Variant, active: bool, actor: Actor | None) -> None:
    """Flip `active` with the F11 rules. The caller holds the product lock."""
    if variant.active == active:
        return
    if active and variant.price is None:
        raise ActivationError(
            gettext_noop("A variant needs a price to be active."),
            reasons=[gettext_noop("No price.")],
        )
    if not active and variant.product.active:
        others = Variant.objects.filter(product_id=variant.product_id, active=True)
        if not others.exclude(pk=variant.pk).exists():
            raise ActivationError(
                gettext_noop("The last active variant of an active product cannot be deactivated."),
                reasons=[gettext_noop("Last active variant.")],
            )
    variant.active = active
    variant.save(update_fields=["active", "updated_at"])
    action = "catalogue.variant_activated" if active else "catalogue.variant_deactivated"
    log(actor, action, object_id=variant.product_id, data=_ids(variant))  # type: ignore[arg-type]


def _apply_price_changes(
    locked: Variant, changes: dict[str, Any], actor: Actor | None, source: prices.PriceSource
) -> None:
    if not any(k in changes for k in _PRICE_FIELDS):
        return
    price = changes.get("price", locked.price)
    compare = changes.get("compare_at_price", locked.compare_at_price)
    price = None if price is None else quantize_money(price)
    compare = None if compare is None else quantize_money(compare)
    if (price, compare) != (locked.price, locked.compare_at_price):
        prices.set_variant_price(locked, price, compare, actor=actor, source=source)


@transaction.atomic
def update_variant(
    variant: Variant,
    *,
    actor: Actor | None,
    source: prices.PriceSource,
    expected_updated_at: datetime | None = None,
    **changes: Any,
) -> Variant:
    """Edit a variant. Price keys need the owner (an unchanged value is ignored). With
    `expected_updated_at` a variant saved since the form was loaded raises StaleEditError."""
    require_actor(actor)
    unknown = set(changes) - set(_PLAIN_FIELDS) - set(_PRICE_FIELDS) - {"active"}
    if unknown:
        raise ValueError(f"Unknown variant fields: {sorted(unknown)}")
    product = lock_product(variant.product_id)
    locked = Variant.objects.select_related("product").get(pk=variant.pk)
    locked.product = product
    if expected_updated_at is not None and locked.updated_at != expected_updated_at:
        raise StaleEditError(gettext_noop("This variant was changed by someone else."))
    if "value1" in changes or "value2" in changes:
        v1 = changes.get("value1", locked.value1)
        v2 = changes.get("value2", locked.value2)
        check_values(product.pk, v1, v2)
        _check_combination(product.pk, v1, v2, locked.pk)
    if "image" in changes:
        _check_image(product.pk, changes["image"])
    if "sku" in changes:
        changes["sku"] = clean_sku(changes["sku"], exclude_pk=locked.pk)
    _check_numbers(
        changes.get("weight_g", locked.weight_g),
        changes.get("low_stock_threshold", locked.low_stock_threshold),
    )
    # Going inactive comes first, so one save can clear the price and switch the variant off.
    deactivating = "active" in changes and not changes["active"] and locked.active
    if deactivating:
        _set_active(locked, False, actor)
    _apply_price_changes(locked, changes, actor, source)
    locked.refresh_from_db()
    locked.product = product
    changed = [f for f in _PLAIN_FIELDS if f in changes and changes[f] != getattr(locked, f)]
    for field in changed:
        setattr(locked, field, changes[field])
    if changed:
        locked.save(update_fields=[*changed, "updated_at"])
        log(
            actor,  # type: ignore[arg-type]
            "catalogue.variant_updated",
            object_id=product.pk,
            data={**_ids(locked), "fields": changed},
        )
    if "active" in changes and not deactivating:
        _set_active(locked, bool(changes["active"]), actor)
    return locked


def _reload(variant: Variant) -> Variant:
    """Fresh row, read after the product lock. A variant deleted meanwhile is a 409."""
    fresh = Variant.objects.filter(pk=variant.pk).first()
    if fresh is None:
        raise ConflictError(
            gettext_noop("This variant no longer exists."),
            reasons=[gettext_noop("Variant already deleted.")],
        )
    return fresh


@transaction.atomic
def set_default_variant(variant: Variant, *, actor: Actor | None) -> Variant:
    require_actor(actor)
    lock_product(variant.product_id)
    fresh = _reload(variant)  # the copy loaded before the lock may be stale
    if not fresh.is_default:
        # `update()` skips auto_now: bump updated_at by hand so an open edit form goes stale
        Variant.objects.filter(product_id=variant.product_id, is_default=True).update(
            is_default=False, updated_at=timezone.now()
        )
        Variant.objects.filter(pk=variant.pk).update(is_default=True, updated_at=timezone.now())
        variant.is_default = True
        log(
            actor,  # type: ignore[arg-type]
            "catalogue.variant_updated",
            object_id=variant.product_id,
            data={**_ids(variant), "fields": ["is_default"]},
        )
    return variant


@transaction.atomic
def delete_variant(variant: Variant, *, actor: Actor | None) -> None:
    """Owner only. Refused for the last variant, the last active variant of an active product,
    or when a later plan reports the variant as in use."""
    require_owner(actor, "Deleting a variant")
    product = lock_product(variant.product_id)
    variant = _reload(variant)
    siblings = Variant.objects.filter(product=product).exclude(pk=variant.pk)
    if not siblings.exists():
        raise ConflictError(
            gettext_noop("A product needs at least one variant."),
            reasons=[gettext_noop("Last variant.")],
        )
    if product.active and variant.active and not siblings.filter(active=True).exists():
        raise ActivationError(
            gettext_noop("This is the last active variant."),
            reasons=[gettext_noop("Last active variant.")],
        )
    blockers = hooks.delete_blockers([variant.pk])
    if blockers:
        raise InUseError(gettext_noop("This variant is in use."), reasons=blockers)
    was_default, data = variant.is_default, _ids(variant)
    try:
        Variant.objects.filter(pk=variant.pk).delete()
    except (ProtectedError, RestrictedError) as exc:
        raise InUseError(
            gettext_noop("This variant is in use."),
            reasons=[gettext_noop("Used by other records.")],
        ) from exc
    if was_default:
        first = siblings.order_by("id").first()
        if first is not None:
            Variant.objects.filter(pk=first.pk).update(is_default=True, updated_at=timezone.now())
    log(actor, "catalogue.variant_deleted", object_id=product.pk, data=data)  # type: ignore[arg-type]


@transaction.atomic
def generate_variants(product: Product, *, actor: Actor | None) -> list[Variant]:
    """Create the missing combinations of option values. Owner: the default variant's price is
    copied (and the new variants are active when the default is); staff: no price, inactive."""
    require_actor(actor)
    locked = lock_product(product.pk)
    options = list(ProductOption.objects.filter(product=locked).prefetch_related("values"))
    if not options:
        return []
    total = math.prod(len(o.values.all()) for o in options)
    if total > MAX_VARIANTS:
        raise LimitError(
            gettext_noop("A product has at most 100 variants."),
            reasons=[gettext_noop("Variant limit reached.")],
        )
    existing = set(Variant.objects.filter(product=locked).values_list("value1_id", "value2_id"))
    default = Variant.objects.filter(product=locked, is_default=True).first()
    copy_price = is_owner(actor) and default is not None and default.price is not None
    created: list[Variant] = []
    for combo in itertools.product(*(list(o.values.all()) for o in options)):
        v1, v2 = combo[0], (combo[1] if len(combo) > 1 else None)
        if (v1.pk, v2.pk if v2 else None) in existing:
            continue
        created.append(
            add_variant(
                locked,
                actor=actor,
                source=prices.FROM_PRODUCT,
                value1=v1,
                value2=v2,
                weight_g=default.weight_g if default else 0,
                price=default.price if copy_price and default else None,
                active=bool(copy_price and default and default.active),
            )
        )
    return created
