"""Product photos: up to 6, re-encoded to WebP (EXIF stripped) plus a 480 x 600 card thumb."""

from typing import IO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max
from django.utils.translation import gettext_noop

from apps.core.imaging import ImageRejected, Processed, normalize_image
from apps.core.uploads import validate_image_upload

from ..errors import ActivationError, ImageRejectedError, LimitError
from ..models import Product, ProductImage
from ._common import Actor, delete_files_on_commit, lock_product, log, require_actor

MAX_SIDE = 1600


def _limit() -> int:
    return int(settings.PRODUCT_IMAGES_MAX)


def _check_room(product_id: int) -> None:
    if ProductImage.objects.filter(product_id=product_id).count() >= _limit():
        raise LimitError(
            f"A product has at most {_limit()} photos.",
            reasons=[gettext_noop("Photo limit reached.")],
        )


def _process(file: IO[bytes]) -> Processed:
    try:
        validate_image_upload(file, max_bytes=settings.PRODUCT_IMAGE_MAX_BYTES)
        return normalize_image(file, max_side=MAX_SIDE, max_pixels=settings.IMAGE_MAX_PIXELS)
    except ValidationError as exc:
        raise ImageRejectedError(errors={"image": list(exc.messages)}) from exc
    except ImageRejected as exc:
        raise ImageRejectedError(errors={"image": [str(exc)]}) from exc


def add_product_image(
    product: Product,
    file: IO[bytes],
    *,
    actor: Actor | None,
    alt_it: str = "",
    alt_en: str = "",
) -> ProductImage:
    """Validate and re-encode first (slow, no lock); then lock the product, recheck the limit
    (two parallel uploads cannot pass 6) and save."""
    require_actor(actor)
    _check_room(product.pk)
    processed = _process(file)
    with transaction.atomic():
        locked = lock_product(product.pk)
        _check_room(locked.pk)
        top = ProductImage.objects.filter(product=locked).aggregate(m=Max("sort"))["m"]
        image = ProductImage(
            product=locked,
            width=processed.width,
            height=processed.height,
            alt_it=alt_it.strip()[:200],
            alt_en=alt_en.strip()[:200],
            sort=0 if top is None else top + 1,
        )
        try:
            image.image.save("image.webp", ContentFile(processed.main), save=False)
            image.thumb.save("thumb.webp", ContentFile(processed.thumb), save=False)
            image.save()
            log(actor, "catalogue.image_added", object_id=locked.pk, data={"image_id": image.pk})  # type: ignore[arg-type]
        except Exception:  # the row rolls back with the transaction, so the files must go too
            for f in (image.image, image.thumb):
                if f and f.name:
                    f.storage.delete(f.name)
            raise
    return image


@transaction.atomic
def update_image_alt(
    image: ProductImage, *, actor: Actor | None, alt_it: str, alt_en: str = ""
) -> ProductImage:
    require_actor(actor)
    lock_product(image.product_id)
    new_it, new_en = alt_it.strip()[:200], alt_en.strip()[:200]
    changed = [f for f, new in (("alt_it", new_it), ("alt_en", new_en)) if new != getattr(image, f)]
    image.alt_it, image.alt_en = new_it, new_en
    if changed:
        image.save(update_fields=["alt_it", "alt_en"])
        log(
            actor,  # type: ignore[arg-type]
            "catalogue.image_updated",
            object_id=image.product_id,
            data={"image_id": image.pk, "fields": changed},
        )
    return image


@transaction.atomic
def move_image(image: ProductImage, direction: str, *, actor: Actor | None) -> None:
    """`direction` is "up" or "down"; sorts are renumbered 0..n-1."""
    require_actor(actor)
    if direction not in ("up", "down"):
        raise ValueError("direction must be 'up' or 'down'")
    lock_product(image.product_id)
    images = list(ProductImage.objects.filter(product_id=image.product_id))
    index = next(i for i, im in enumerate(images) if im.pk == image.pk)
    target = index - 1 if direction == "up" else index + 1
    if 0 <= target < len(images):
        images[index], images[target] = images[target], images[index]
    for i, im in enumerate(images):
        if im.sort != i:
            ProductImage.objects.filter(pk=im.pk).update(sort=i)
    log(
        actor,  # type: ignore[arg-type]
        "catalogue.image_moved",
        object_id=image.product_id,
        data={"image_id": image.pk, "direction": direction},
    )


@transaction.atomic
def delete_image(image: ProductImage, *, actor: Actor | None) -> None:
    """Variants using the image lose it (SET_NULL). The last photo of an active product stays."""
    require_actor(actor)
    product = lock_product(image.product_id)
    if product.active and ProductImage.objects.filter(product=product).count() <= 1:
        raise ActivationError(
            gettext_noop("An active product needs at least one photo."),
            reasons=[gettext_noop("Last photo.")],
        )
    files = [image.image, image.thumb]
    image_id = image.pk
    image.delete()
    delete_files_on_commit(files)
    log(actor, "catalogue.image_removed", object_id=product.pk, data={"image_id": image_id})  # type: ignore[arg-type]
