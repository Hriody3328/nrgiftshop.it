"""Categories, occasions and recipients (owner only): save, move up / down, delete."""

from typing import IO, Any, Literal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max, ProtectedError
from django.utils.text import slugify
from django.utils.translation import gettext_noop

from apps.core.imaging import ImageRejected, normalize_image
from apps.core.uploads import validate_image_upload

from ..errors import ImageRejectedError, InUseError, ValidationFailed
from ..models import Category, Occasion, Recipient
from ._common import Actor, delete_files_on_commit, log, require_owner

Kind = Literal["category", "occasion", "recipient"]
MODELS: dict[str, type[Any]] = {"category": Category, "occasion": Occasion, "recipient": Recipient}
IMAGE_KINDS = ("category", "occasion")
TERM_IMAGE_SIDE = 1200


def model_for(kind: str) -> type[Any]:
    try:
        return MODELS[kind]
    except KeyError:
        raise ValueError(f"Unknown taxonomy kind: {kind}") from None


def _unique_slug(model: type[Any], text: str, exclude_pk: int | None = None) -> str:
    base, n = slugify(text)[:70].strip("-") or "term", 1
    while True:
        candidate = base if n == 1 else f"{base}-{n}"
        if not model.objects.filter(slug=candidate).exclude(pk=exclude_pk).exists():
            return candidate
        n += 1


def _process_image(file: IO[bytes]) -> bytes:
    try:
        validate_image_upload(file, max_bytes=settings.PRODUCT_IMAGE_MAX_BYTES)
        return normalize_image(
            file, max_side=TERM_IMAGE_SIDE, max_pixels=settings.IMAGE_MAX_PIXELS
        ).main
    except ValidationError as exc:
        raise ImageRejectedError(errors={"image": list(exc.messages)}) from exc
    except ImageRejected as exc:
        raise ImageRejectedError(errors={"image": [str(exc)]}) from exc


def _set_image(term: Any, kind: str, file: IO[bytes] | None, clear: bool) -> None:
    if kind not in IMAGE_KINDS or (file is None and not clear):
        return
    if term.image:
        delete_files_on_commit([term.image])  # snapshot of the old name, runs only on commit
    if file is not None:
        term.image.save("image.webp", ContentFile(_process_image(file)), save=False)
    else:
        term.image = None


@transaction.atomic
def save_term(
    kind: str,
    *,
    actor: Actor | None,
    instance: Any = None,
    name_it: str,
    name_en: str = "",
    slug: str = "",
    image: IO[bytes] | None = None,
    clear_image: bool = False,
    active: bool | None = None,
) -> Any:
    """Create (instance=None) or edit. The slug is generated from the Italian name once and
    only changes when given. `active` applies to categories only."""
    require_owner(actor, "Editing categories")
    model = model_for(kind)
    name_it = name_it.strip()
    if not name_it:
        raise ValidationFailed(errors={"name_it": [gettext_noop("The Italian name is required.")]})
    creating = instance is None
    term = model() if creating else instance
    term.name_it, term.name_en = name_it, name_en.strip()
    if creating:
        top = model.objects.aggregate(m=Max("sort"))["m"]
        term.sort = 0 if top is None else top + 1
        term.slug = _unique_slug(model, slug or name_it)
    elif slug and slug != term.slug:
        term.slug = _unique_slug(model, slug, exclude_pk=term.pk)
    if kind == "category" and active is not None:
        term.active = active
    _set_image(term, kind, image, clear_image)
    term.save()
    log(
        actor,  # type: ignore[arg-type]
        f"catalogue.{kind}_{'created' if creating else 'updated'}",
        object_type=f"catalogue.{kind}",
        object_id=term.pk,
    )
    return term


@transaction.atomic
def move_term(kind: str, term: Any, direction: str, *, actor: Actor | None) -> None:
    """Swap with the neighbour; `sort` is renumbered 0..n-1 so duplicates cannot stick."""
    require_owner(actor, "Reordering categories")
    if direction not in ("up", "down"):
        raise ValueError("direction must be 'up' or 'down'")
    model = model_for(kind)
    rows = list(model.objects.select_for_update().order_by("sort", "id"))
    index = next(i for i, r in enumerate(rows) if r.pk == term.pk)
    target = index - 1 if direction == "up" else index + 1
    if 0 <= target < len(rows):
        rows[index], rows[target] = rows[target], rows[index]
    for i, row in enumerate(rows):
        if row.sort != i:
            model.objects.filter(pk=row.pk).update(sort=i)
            row.sort = i
    term.sort = next(r.sort for r in rows if r.pk == term.pk)


@transaction.atomic
def delete_term(kind: str, term: Any, *, actor: Actor | None) -> None:
    """A category with products cannot go. Deleting an occasion / recipient removes its links."""
    require_owner(actor, "Deleting categories")
    model_for(kind)
    if kind == "category" and term.products.exists():
        raise InUseError(
            gettext_noop("This category still has products."),
            reasons=[gettext_noop("Move its products first.")],
        )
    pk, image = term.pk, getattr(term, "image", None)
    try:
        term.delete()
    except ProtectedError as exc:
        raise InUseError(gettext_noop("This category still has products.")) from exc
    if image:
        delete_files_on_commit([image])
    log(
        actor,  # type: ignore[arg-type]
        f"catalogue.{kind}_deleted",
        object_type=f"catalogue.{kind}",
        object_id=pk,
    )
