"""Products: create, edit (with stale-edit guard), activate, duplicate, delete, slugs."""

import re
import uuid
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, RestrictedError
from django.utils.text import slugify
from django.utils.translation import gettext_noop

from .. import hooks, selectors
from ..errors import (
    ActivationError,
    ConflictError,
    InUseError,
    StaleEditError,
    ValidationFailed,
)
from ..models import (
    Category,
    Occasion,
    OptionValue,
    Product,
    ProductImage,
    ProductOption,
    Recipient,
    Variant,
)
from . import prices, variants
from ._common import (
    Actor,
    delete_files_on_commit,
    is_owner,
    lock_product,
    log,
    require_actor,
    require_owner,
)

TEXT_FIELDS = (
    "name_it",
    "name_en",
    "short_it",
    "short_en",
    "description_it",
    "description_en",
    "contents_it",
    "contents_en",
    "origin_it",
    "origin_en",
)
FLAG_FIELDS = ("is_new", "is_bestseller_pin", "returnable")
SLUG_FIELDS = ("slug_it", "slug_en")
_CREATE_ONLY = ("is_demo", "created_at")
_SLUG_RE = re.compile(r"^[-a-z0-9_]{1,160}$")
_SLUG_ATTEMPTS = 200


# --- slugs --------------------------------------------------------------


def _slug_base(name: str) -> str:
    return slugify(name)[:150].strip("-") or "prodotto"


def unique_slug(name: str, columns: tuple[str, ...], exclude_pk: int | None = None) -> str:
    """Accents stripped; a collision in any of `columns` gives `-2`, `-3`, ..."""
    base = _slug_base(name)
    for n in range(1, _SLUG_ATTEMPTS + 1):
        candidate = base if n == 1 else f"{base}-{n}"
        taken = any(
            Product.objects.filter(**{c: candidate})
            .exclude(pk__in=[exclude_pk] if exclude_pk else [])
            .exists()
            for c in columns
        )
        if not taken:
            return candidate
    return f"{base[:140]}-{uuid.uuid4().hex[:8]}"  # a crowded name: never loop for ever


def _validate_slug(column: str, value: str, product: Product) -> str:
    value = value.strip().lower()
    if not _SLUG_RE.match(value):
        raise ValidationFailed(
            errors={column: [gettext_noop("Use lowercase letters, digits and dashes.")]}
        )
    if Product.objects.filter(**{column: value}).exclude(pk=product.pk).exists():
        raise ValidationFailed(errors={column: [gettext_noop("This slug is already used.")]})
    return value


# --- create -------------------------------------------------------------


def _check_fields(fields: dict[str, Any], allowed: tuple[str, ...]) -> None:
    unknown = set(fields) - set(allowed)
    if unknown:
        raise ValueError(f"Unknown product fields: {sorted(unknown)}")


def _norm(text: str) -> str:
    """Browsers post CRLF in textareas; the database keeps LF (so an unchanged text stays equal)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _require_name(name_it: str) -> str:
    name_it = name_it.strip()
    if not name_it:
        raise ValidationFailed(errors={"name_it": [gettext_noop("The Italian name is required.")]})
    return name_it


@transaction.atomic
def create_product(
    *,
    actor: Actor | None,
    category: Category,
    name_it: str,
    occasions: Iterable[Occasion] = (),
    recipients: Iterable[Recipient] = (),
    sku: str = "",
    price: Decimal | int | str | None = None,
    compare_at_price: Decimal | int | str | None = None,
    weight_g: int = 0,
    price_source: prices.PriceSource = prices.FROM_PRODUCT,
    **fields: Any,
) -> Product:
    """Product (inactive) plus its default variant, in one transaction. Staff cannot give a
    price; the variant then has none and stays inactive until the owner sets one."""
    require_actor(actor)
    _check_fields(fields, (*TEXT_FIELDS, *FLAG_FIELDS, *_CREATE_ONLY))
    name_it = _require_name(name_it)
    name_en = str(fields.get("name_en", "")).strip()
    slug_it = unique_slug(name_it, ("slug_it", "slug_en") if not name_en else ("slug_it",))
    slug_en = unique_slug(name_en, ("slug_en",)) if name_en else slug_it
    fields = {k: _norm(v) if isinstance(v, str) else v for k, v in fields.items()}
    try:
        with transaction.atomic():
            product = Product.objects.create(
                category=category,
                slug_it=slug_it,
                slug_en=slug_en,
                **{**fields, "name_it": name_it},
            )
    except IntegrityError as exc:  # another save took the same slug between check and insert
        raise ConflictError(
            gettext_noop("A product with this name was just created. Try again."),
            reasons=[gettext_noop("Slug already used.")],
        ) from exc
    product.occasions.set(list(occasions))
    product.recipients.set(list(recipients))
    variant = variants.add_variant(
        product,
        actor=actor,
        source=price_source,
        sku=sku,
        weight_g=weight_g,
        price=price,
        compare_at_price=compare_at_price,
        active=price is not None,
    )
    log(actor, "catalogue.product_created", object_id=product.pk, data={"sku": variant.sku})  # type: ignore[arg-type]
    return product


# --- update -------------------------------------------------------------


def _m2m_ids(product: Product, name: str) -> set[int]:
    return set(getattr(product, name).values_list("pk", flat=True))


def _apply_slugs(product: Product, changes: dict[str, Any], actor: Actor | None) -> list[str]:
    changed: list[str] = []
    for column in SLUG_FIELDS:
        if column in changes and changes[column] != getattr(product, column):
            require_owner(actor, "Editing a slug")
            setattr(product, column, _validate_slug(column, changes[column], product))
            changed.append(column)
    first_english = (
        "name_en" in changes
        and not product.name_en
        and changes["name_en"].strip()
        and "slug_en" not in changed
        and product.slug_en == product.slug_it
    )
    if first_english:  # slug_en is set once, when the English name first appears
        product.slug_en = unique_slug(changes["name_en"], ("slug_en",), exclude_pk=product.pk)
        changed.append("slug_en")
    return changed


def _apply_changes(product: Product, changes: dict[str, Any], actor: Actor | None) -> list[str]:
    changed = _apply_slugs(product, changes, actor)
    for field in (*TEXT_FIELDS, *FLAG_FIELDS, "category"):
        if field not in changes:
            continue
        new = _norm(changes[field]) if isinstance(changes[field], str) else changes[field]
        if field == "name_it":
            new = _require_name(new)
        if new != getattr(product, field):
            setattr(product, field, new)
            changed.append(field)
    return changed


@transaction.atomic
def update_product(
    product: Product, *, actor: Actor | None, loaded_at: datetime, **changes: Any
) -> Product:
    """Edit texts, flags, category, occasions, recipients (slugs: owner only). A form loaded
    before the last save (`loaded_at` != updated_at) raises StaleEditError."""
    require_actor(actor)
    _check_fields(
        changes, (*TEXT_FIELDS, *FLAG_FIELDS, *SLUG_FIELDS, "category", "occasions", "recipients")
    )
    locked = lock_product(product.pk)
    if locked.updated_at != loaded_at:
        raise StaleEditError(gettext_noop("This product was changed by someone else."))
    changed = _apply_changes(locked, changes, actor)
    for relation in ("occasions", "recipients"):
        if relation in changes:
            new_ids = {o.pk for o in changes[relation]}
            if new_ids != _m2m_ids(locked, relation):
                getattr(locked, relation).set(list(changes[relation]))
                changed.append(relation)
    if changed:
        locked.save()
        log(actor, "catalogue.product_updated", object_id=locked.pk, data={"fields": changed})  # type: ignore[arg-type]
    return locked


@transaction.atomic
def update_product_and_variant(
    product: Product,
    *,
    actor: Actor | None,
    loaded_at: datetime,
    product_changes: dict[str, Any],
    variant_id: int | None,
    variant_loaded_at: datetime | None,
    variant_changes: dict[str, Any],
) -> Product:
    """The edit form of a product: product fields plus, when the form showed them, the one
    variant. All or nothing. `variant_id` / `variant_loaded_at` say which variant the form
    showed and when; if the product has meanwhile gained or lost options (so the form shows
    other fields than the product now has), or the variant was saved elsewhere, the save is
    refused with StaleEditError instead of writing values the user never saw."""
    locked = update_product(product, actor=actor, loaded_at=loaded_at, **product_changes)
    current = selectors.current_single_variant(locked.pk)  # fresh read under the product lock
    shown = variant_id is not None and variant_loaded_at is not None
    if not shown and current is None:
        return locked  # a multi-variant form: only the product part exists
    if not shown or current is None or current.pk != variant_id:
        raise StaleEditError(gettext_noop("This product was changed by someone else."))
    variants.update_variant(
        current,
        actor=actor,
        source=prices.FROM_PRODUCT,
        expected_updated_at=variant_loaded_at,
        **variant_changes,
    )
    return locked


# --- activate -----------------------------------------------------------


def activation_problems(product: Product) -> list[str]:
    """Why this product cannot be active (F11). Empty list = ready."""
    problems = []
    if not product.name_it.strip():
        problems.append(gettext_noop("Italian name missing."))
    if product.category_id is None:
        problems.append(gettext_noop("Category missing."))
    if not ProductImage.objects.filter(product=product).exists():
        problems.append(gettext_noop("At least one photo is needed."))
    if not Variant.objects.filter(product=product, active=True, price__isnull=False).exists():
        problems.append(gettext_noop("At least one active variant with a price is needed."))
    return problems


@transaction.atomic
def set_product_active(product: Product, active: bool, *, actor: Actor | None) -> Product:
    require_actor(actor)
    locked = lock_product(product.pk)
    if active and not locked.active:
        problems = activation_problems(locked)
        if problems:
            raise ActivationError(
                gettext_noop("This product cannot go online yet."),
                reasons=problems,
            )
    if locked.active != active:
        locked.active = active
        locked.save(update_fields=["active", "updated_at"])
        action = "catalogue.product_activated" if active else "catalogue.product_deactivated"
        log(actor, action, object_id=locked.pk)  # type: ignore[arg-type]
    product.active, product.updated_at = locked.active, locked.updated_at
    return locked


# --- duplicate ----------------------------------------------------------


def _copy_images(source: Product, copy: Product) -> dict[int, ProductImage]:
    mapping: dict[int, ProductImage] = {}
    created: list[ProductImage] = []
    try:
        for old in ProductImage.objects.filter(product=source):
            with old.image.open("rb") as f:
                main = f.read()
            with old.thumb.open("rb") as f:
                thumb = f.read()
            new = ProductImage(
                product=copy,
                width=old.width,
                height=old.height,
                alt_it=old.alt_it,
                alt_en=old.alt_en,
                sort=old.sort,
            )
            new.image.save("image.webp", ContentFile(main), save=False)
            new.thumb.save("thumb.webp", ContentFile(thumb), save=False)
            new.save()
            created.append(new)
            mapping[old.pk] = new
    except Exception:
        _delete_files(created)
        raise
    return mapping


def _copy_options(source: Product, copy: Product) -> dict[int, OptionValue]:
    mapping: dict[int, OptionValue] = {}
    for option in ProductOption.objects.filter(product=source).prefetch_related("values"):
        new_option = ProductOption.objects.create(
            product=copy, position=option.position, name_it=option.name_it, name_en=option.name_en
        )
        for value in option.values.all():
            mapping[value.pk] = OptionValue.objects.create(
                option=new_option, value_it=value.value_it, value_en=value.value_en, sort=value.sort
            )
    return mapping


@transaction.atomic
def duplicate_product(product: Product, *, actor: Actor | None) -> Product:
    """Always inactive. An owner's copy keeps prices; a staff copy has none."""
    require_actor(actor)
    source = Product.objects.get(pk=product.pk)
    copy = Product.objects.create(
        category=source.category,
        slug_it=unique_slug(source.name_it, ("slug_it", "slug_en")),
        slug_en=unique_slug(source.name_it, ("slug_it", "slug_en")),
        **{f: getattr(source, f) for f in (*TEXT_FIELDS, *FLAG_FIELDS)},
    )
    if source.name_en:
        copy.slug_en = unique_slug(source.name_en, ("slug_en",), exclude_pk=copy.pk)
        copy.save(update_fields=["slug_en"])
    copy.occasions.set(source.occasions.all())
    copy.recipients.set(source.recipients.all())
    images = _copy_images(source, copy)
    try:
        values = _copy_options(source, copy)
        keep_price = is_owner(actor)
        for old in Variant.objects.filter(product=source).order_by("-is_default", "id"):
            variants.add_variant(
                copy,
                actor=actor,
                source=prices.FROM_COPY,
                value1=values.get(old.value1_id) if old.value1_id else None,
                value2=values.get(old.value2_id) if old.value2_id else None,
                weight_g=old.weight_g,
                image=images.get(old.image_id) if old.image_id else None,
                low_stock_threshold=old.low_stock_threshold,
                price=old.price if keep_price else None,
                compare_at_price=old.compare_at_price if keep_price else None,
            )
        log(actor, "catalogue.product_duplicated", object_id=copy.pk, data={"source_id": source.pk})  # type: ignore[arg-type]
    except Exception:  # the rows roll back with the transaction; the copied files must go too
        _delete_files(images.values())
        raise
    return copy


def _delete_files(copies: Iterable[ProductImage]) -> None:
    for new in copies:
        for f in (new.image, new.thumb):
            if f.name:
                f.storage.delete(f.name)


# --- delete -------------------------------------------------------------


@transaction.atomic
def delete_product(product: Product, *, actor: Actor | None) -> None:
    """Owner only. Refused while a later-plan hook reports a variant as in use (the PROTECT
    FKs of those plans are the backstop). Files are removed after the commit."""
    require_owner(actor, "Deleting a product")
    locked = lock_product(product.pk)
    rows = list(Variant.objects.filter(product=locked).values_list("pk", "sku"))
    blockers = hooks.delete_blockers([pk for pk, _ in rows])
    if blockers:
        raise InUseError(
            gettext_noop("This product is in use; deactivate it instead."),
            reasons=blockers,
        )
    files = [
        f for img in ProductImage.objects.filter(product=locked) for f in (img.image, img.thumb)
    ]
    product_id = locked.pk
    try:
        locked.delete()
    except (ProtectedError, RestrictedError) as exc:
        raise InUseError(
            gettext_noop("This product is in use; deactivate it instead."),
            reasons=[gettext_noop("Used by other records.")],
        ) from exc
    delete_files_on_commit(files)
    log(
        actor,  # type: ignore[arg-type]
        "catalogue.product_deleted",
        object_id=product_id,
        data={"skus": [sku for _, sku in rows]},
    )
