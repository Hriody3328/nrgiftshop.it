"""Options (max 2 per product) and their values. Variants always follow the options."""

from collections.abc import Collection, Sequence
from uuid import uuid4

from django.db import transaction
from django.db.models import Max, ProtectedError, Q, RestrictedError
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from ..errors import (
    ConflictError,
    InUseError,
    LimitError,
    PermissionDeniedError,
    ValidationFailed,
)
from ..models import OptionValue, Product, ProductOption, Variant
from ._common import Actor, is_owner, lock_product, log, require_actor

MAX_OPTIONS = 2
MAX_VALUES = 50  # per option
MAX_VALUE_LENGTH = 60  # the column size
ValueInput = str | tuple[str, str]
ValueRow = tuple[int | None, str, str]  # (id of an existing value or None, IT, EN)


def _too_many() -> LimitError:
    return LimitError(
        gettext_noop("An option has at most 50 values."),
        reasons=[gettext_noop("Value limit reached.")],
    )


def _clean_values(values: Sequence[ValueInput]) -> list[tuple[str, str]]:
    cleaned: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in values:
        it, en = (item, "") if isinstance(item, str) else item
        it, en = it.strip(), en.strip()
        if not it:
            continue
        if len(it) > MAX_VALUE_LENGTH or len(en) > MAX_VALUE_LENGTH:
            raise ValidationFailed(
                errors={"values": [gettext_noop("A value can have at most 60 characters.")]}
            )
        if it in seen:
            message = gettext("Duplicate value: %(value)s.") % {"value": it}
            raise ValidationFailed(errors={"values": [message]})
        seen.add(it)
        cleaned.append((it, en))
        if len(cleaned) > MAX_VALUES:
            raise _too_many()
    if not cleaned:
        raise ValidationFailed(errors={"values": [gettext_noop("Give at least one value.")]})
    return cleaned


def _name(name_it: str) -> str:
    name_it = name_it.strip()
    if not name_it:
        raise ValidationFailed(errors={"name_it": [gettext_noop("The option name is required.")]})
    return name_it


@transaction.atomic
def add_option(
    product: Product,
    *,
    actor: Actor | None,
    name_it: str,
    name_en: str = "",
    values: Sequence[ValueInput],
) -> ProductOption:
    """Add option 1 or 2. Existing variants get the new option's first value."""
    require_actor(actor)
    locked = lock_product(product.pk)
    name_it, vals = _name(name_it), _clean_values(values)
    count = ProductOption.objects.filter(product=locked).count()
    if count >= MAX_OPTIONS:
        raise LimitError(
            gettext_noop("A product has at most 2 options."),
            reasons=[gettext_noop("Option limit reached.")],
        )
    option = ProductOption.objects.create(
        product=locked, position=count + 1, name_it=name_it, name_en=name_en.strip()
    )
    created = [
        OptionValue.objects.create(option=option, value_it=it, value_en=en, sort=i)
        for i, (it, en) in enumerate(vals)
    ]
    field = f"value{option.position}"
    Variant.objects.filter(product=locked).update(**{field: created[0]}, updated_at=timezone.now())
    log(actor, "catalogue.option_added", object_id=locked.pk, data={"option_id": option.pk})  # type: ignore[arg-type]
    return option


@transaction.atomic
def update_option(
    option: ProductOption, *, actor: Actor | None, name_it: str, name_en: str = ""
) -> ProductOption:
    require_actor(actor)
    lock_product(option.product_id)
    new_it, new_en = _name(name_it), name_en.strip()
    changed = [
        f for f, new in (("name_it", new_it), ("name_en", new_en)) if new != getattr(option, f)
    ]
    option.name_it, option.name_en = new_it, new_en
    if changed:
        option.save(update_fields=["name_it", "name_en"])
        log(
            actor,  # type: ignore[arg-type]
            "catalogue.option_updated",
            object_id=option.product_id,
            data={"option_id": option.pk, "fields": changed},
        )
    return option


@transaction.atomic
def remove_option(option: ProductOption, *, actor: Actor | None) -> None:
    """Only the highest position can go. Refused when variants would become identical."""
    require_actor(actor)
    lock_product(option.product_id)
    highest = ProductOption.objects.filter(product_id=option.product_id).aggregate(
        m=Max("position")
    )["m"]
    if option.position != highest:
        raise ConflictError(
            gettext_noop("Remove option 2 first."),
            reasons=[gettext_noop("Only the last option can go.")],
        )
    variants = Variant.objects.filter(product_id=option.product_id)
    remaining = (
        set(variants.values_list("value1_id", flat=True)) if option.position == 2 else {None}
    )
    if variants.count() != len(remaining):
        raise ConflictError(
            gettext_noop("Variants would become identical."),
            reasons=[gettext_noop("Delete the extra variants first.")],
        )
    variants.update(**{f"value{option.position}": None}, updated_at=timezone.now())
    option.delete()
    log(actor, "catalogue.option_removed", object_id=option.product_id, data={"position": highest})  # type: ignore[arg-type]


@transaction.atomic
def add_value(
    option: ProductOption, *, actor: Actor | None, value_it: str, value_en: str = ""
) -> OptionValue:
    require_actor(actor)
    lock_product(option.product_id)
    (it, en), *_ = _clean_values([(value_it, value_en)])
    if OptionValue.objects.filter(option=option, value_it=it).exists():
        raise ValidationFailed(errors={"value_it": [gettext_noop("This value already exists.")]})
    if OptionValue.objects.filter(option=option).count() >= MAX_VALUES:
        raise _too_many()
    top = OptionValue.objects.filter(option=option).aggregate(m=Max("sort"))["m"]
    value = OptionValue.objects.create(
        option=option, value_it=it, value_en=en, sort=0 if top is None else top + 1
    )
    log(
        actor,  # type: ignore[arg-type]
        "catalogue.value_added",
        object_id=option.product_id,
        data={"option_id": option.pk, "value_id": value.pk},
    )
    return value


def _priced_variant_uses(value: OptionValue) -> bool:
    return (
        Variant.objects.filter(price__isnull=False)
        .filter(Q(value1=value) | Q(value2=value))
        .exists()
    )


@transaction.atomic
def update_value(
    value: OptionValue, *, actor: Actor | None, value_it: str, value_en: str = ""
) -> OptionValue:
    require_actor(actor)
    lock_product(value.option.product_id)
    (it, en), *_ = _clean_values([(value_it, value_en)])
    clash = OptionValue.objects.filter(option_id=value.option_id, value_it=it).exclude(pk=value.pk)
    if clash.exists():
        raise ValidationFailed(errors={"value_it": [gettext_noop("This value already exists.")]})
    changed = [f for f, new in (("value_it", it), ("value_en", en)) if new != getattr(value, f)]
    if changed and not is_owner(actor) and _priced_variant_uses(value):
        # A label is what a customer reads next to a price: relabelling it re-prices the variant.
        raise PermissionDeniedError("Renaming a value with a priced variant is for the owner only.")
    value.value_it, value.value_en = it, en
    if changed:
        value.save(update_fields=["value_it", "value_en"])
        log(
            actor,  # type: ignore[arg-type]
            "catalogue.value_renamed",
            object_id=value.option.product_id,
            data={"option_id": value.option_id, "value_id": value.pk, "fields": changed},
        )
    return value


@transaction.atomic
def move_value(value: OptionValue, direction: str, *, actor: Actor | None) -> None:
    """`direction` is "up" or "down"; sorts are renumbered 0..n-1."""
    require_actor(actor)
    if direction not in ("up", "down"):
        raise ValueError("direction must be 'up' or 'down'")
    lock_product(value.option.product_id)
    siblings = list(OptionValue.objects.filter(option_id=value.option_id))
    index = next(i for i, v in enumerate(siblings) if v.pk == value.pk)
    target = index - 1 if direction == "up" else index + 1
    if 0 <= target < len(siblings):
        siblings[index], siblings[target] = siblings[target], siblings[index]
    for i, v in enumerate(siblings):
        if v.sort != i:
            OptionValue.objects.filter(pk=v.pk).update(sort=i)
    log(
        actor,  # type: ignore[arg-type]
        "catalogue.value_moved",
        object_id=value.option.product_id,
        data={"option_id": value.option_id, "value_id": value.pk, "direction": direction},
    )


@transaction.atomic
def remove_value(value: OptionValue, *, actor: Actor | None) -> None:
    """Refused while a variant uses the value (RESTRICT) or when it is the option's last."""
    require_actor(actor)
    product_id = value.option.product_id
    lock_product(product_id)
    used = Variant.objects.filter(product_id=product_id)
    if used.filter(value1=value).exists() or used.filter(value2=value).exists():
        raise InUseError(
            gettext_noop("A variant uses this value."),
            reasons=[gettext_noop("Delete the variants first.")],
        )
    if OptionValue.objects.filter(option_id=value.option_id).count() <= 1:
        raise ConflictError(
            gettext_noop("An option needs at least one value."),
            reasons=[gettext_noop("Last value.")],
        )
    value_id, option_id = value.pk, value.option_id
    try:
        value.delete()
    except (ProtectedError, RestrictedError) as exc:
        raise InUseError(gettext_noop("A variant uses this value.")) from exc
    log(
        actor,  # type: ignore[arg-type]
        "catalogue.value_removed",
        object_id=product_id,
        data={"option_id": option_id, "value_id": value_id},
    )


@transaction.atomic
def save_option(
    option: ProductOption,
    *,
    actor: Actor | None,
    name_it: str,
    name_en: str = "",
    rows: Sequence[ValueRow],
    known: Collection[int],
) -> None:
    """The edit dialog's one Save: name, values and their order, all or nothing.

    `known` = the values the form was opened with. One of them without a row is removed; a value
    added meanwhile by someone else is not in `known`, so it stays (at the end). Every step goes
    through the single-value services, so their rules hold: a used value cannot go, relabelling a
    priced one is for the owner."""
    require_actor(actor)
    lock_product(option.product_id)
    _clean_values([(it, en) for _pk, it, en in rows])
    update_option(option, actor=actor, name_it=name_it, name_en=name_en)
    current = {v.pk: v for v in OptionValue.objects.filter(option=option)}
    kept = {pk for pk, _it, _en in rows if pk is not None}
    if not kept <= current.keys():
        raise ConflictError(
            gettext_noop("This option was changed by someone else. Reload the page and try again.")
        )
    gone = {v.value_it: v for pk, v in current.items() if pk in known and pk not in kept}
    plan: list[tuple[OptionValue | None, str, str]] = []
    for pk, it, en in rows:  # removed and typed again: the same value, still on its variants
        same = current[pk] if pk is not None else gone.pop(it.strip(), None)
        plan.append((same, it.strip(), en.strip()))

    order: dict[int, int] = {}

    def add_new() -> None:
        for i, (value, it, en) in enumerate(plan):
            if value is None:
                order[add_value(option, actor=actor, value_it=it, value_en=en).pk] = i

    replaced = all(value is None for value, _it, _en in plan)
    if replaced:  # an option is never without a value, so the new ones come first
        add_new()
    for removed in gone.values():
        remove_value(removed, actor=actor)
    for value, it, _en in plan:  # free the old names first, so that two values can swap theirs
        if value is not None and value.value_it != it:
            OptionValue.objects.filter(pk=value.pk).update(value_it=uuid4().hex)
    for i, (value, it, en) in enumerate(plan):
        if value is not None:
            order[value.pk] = i
            if (value.value_it, value.value_en) != (it, en):
                update_value(value, actor=actor, value_it=it, value_en=en)
    if not replaced:
        add_new()
    _reorder(option, order, actor)


def _reorder(option: ProductOption, order: dict[int, int], actor: Actor | None) -> None:
    values = list(OptionValue.objects.filter(option=option))
    wanted = sorted(values, key=lambda v: order.get(v.pk, len(order)))
    for i, value in enumerate(wanted):
        if value.sort != i:
            OptionValue.objects.filter(pk=value.pk).update(sort=i)
    if wanted != values:
        log(
            actor,  # type: ignore[arg-type]
            "catalogue.value_moved",
            object_id=option.product_id,
            data={"option_id": option.pk, "order": [v.pk for v in wanted]},
        )
