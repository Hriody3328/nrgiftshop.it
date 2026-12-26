"""Banner writes (plan-009 slice A): create, update, publish, end, unpublish, duplicate, delete.

Owner-only, re-checked on a fresh actor inside the transaction; every write locks the one row.
Uploads are checked and re-encoded before the transaction. New files are dropped on rollback,
replaced ones are deleted after commit. Audit rows hold ids, the slot and field names only.
"""

import contextlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import IO, Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.accounts.actors import SYSTEM
from apps.audit.services import log_activity
from apps.core.files import delete_files_on_commit
from apps.core.imaging import BannerProcessed, ImageRejected, normalize_banner
from apps.core.uploads import validate_image_upload

from .. import banner_rules
from ..banner_models import Banner, BannerStatus, Focus, LinkKind, Position, Slot, Tone
from ..errors import BannerInvalid, BannerNotFound, BannerStateError, StaleBanner
from ._common import require_owner

_HERO_ONLY = (
    "eyebrow_it", "eyebrow_en", "accent_it", "accent_en", "cta2_text_it", "cta2_text_en",
    "cta2_kind", "cta2_ref",
)  # fmt: skip
_TEXTS = (
    "name", "eyebrow_it", "eyebrow_en", "headline_it", "headline_en", "accent_it", "accent_en",
    "text_it", "text_en", "cta_text_it", "cta_text_en", "cta2_text_it", "cta2_text_en",
)  # fmt: skip
_CHOICES = (("position", Position), ("tone", Tone), ("focus", Focus))
_FILES = ("image", "image_small", "image_mobile")

Errors = dict[str, list[str]]


@dataclass(frozen=True)
class BannerInput:
    slot: str
    name: str
    eyebrow_it: str = ""
    eyebrow_en: str = ""
    headline_it: str = ""
    headline_en: str = ""
    accent_it: str = ""
    accent_en: str = ""
    text_it: str = ""
    text_en: str = ""
    cta_text_it: str = ""
    cta_text_en: str = ""
    cta_kind: str = ""
    cta_ref: str = ""
    cta2_text_it: str = ""
    cta2_text_en: str = ""
    cta2_kind: str = ""
    cta2_ref: str = ""
    position: str = Position.LEFT
    tone: str = Tone.LIGHT
    focus: str = Focus.MIDDLE_CENTER
    starts_at: datetime | None = None  # aware
    ends_at: datetime | None = None  # aware
    image: IO[bytes] | None = None
    image_mobile: IO[bytes] | None = None
    remove_image_mobile: bool = False


def _err(errors: Errors, field: str, message: str) -> None:
    errors.setdefault(field, []).append(message)


# --- input ------------------------------------------------------------------------------------
def _max_length(name: str) -> int:
    return int(getattr(Banner._meta.get_field(name), "max_length", 0))


def _clean_scalars(data: BannerInput, errors: Errors) -> dict[str, Any]:
    """Texts, links and look as they will be stored. Dates and images are handled apart.
    A link without its target is allowed here (drafts); `_check_complete` refuses it."""
    hero = data.slot == Slot.HERO
    out: dict[str, Any] = {}
    for name in _TEXTS:
        value = str(getattr(data, name) or "").replace("\x00", "").strip()
        if not hero and name in _HERO_ONLY:
            value = ""
        limit = _max_length(name)
        if len(value) > limit:
            _err(errors, name, f"At most {limit} characters.")
        out[name] = value
    if not out["name"]:
        _err(errors, "name", "Give the banner a name.")
    host = urlsplit(settings.SITE_URL).netloc
    for prefix in ("cta", "cta2"):
        kind = str(getattr(data, f"{prefix}_kind") or "")
        ref = str(getattr(data, f"{prefix}_ref") or "").replace("\x00", "").strip()
        if not hero and prefix == "cta2":
            kind = ""
        if not kind:
            ref = ""
        elif kind not in LinkKind.values:
            _err(errors, f"{prefix}_kind", "Choose where the button goes.")
            kind, ref = "", ""
        elif ref or not banner_rules.needs_ref(kind):
            try:
                ref = banner_rules.clean_link(kind, ref, site_host=host)
            except ValueError as exc:
                _err(errors, f"{prefix}_ref", str(exc))
                ref = ""
        out[f"{prefix}_kind"], out[f"{prefix}_ref"] = kind, ref
    for name, choices in _CHOICES:
        out[name] = getattr(data, name)
        if out[name] not in choices.values:
            _err(errors, name, "Choose one of the options.")
    return out


def _check_complete(values: dict[str, Any], *, has_image: bool, errors: Errors) -> None:
    """What a published banner needs (also enforced by the DB checks, AC5)."""
    if not has_image and "image" not in errors:
        _err(errors, "image", "Choose an image.")
    for name, message in (
        ("headline_it", "Write the Italian headline."),
        ("cta_text_it", "Write the Italian button text."),
        ("cta_kind", "Choose where the button goes."),
    ):
        if not values[name] and name not in errors:
            _err(errors, name, message)
    if values["cta2_kind"] and not values["cta2_text_it"]:
        _err(errors, "cta2_text_it", "Write the Italian text of the second button.")
    for prefix in ("cta", "cta2"):
        kind = values[f"{prefix}_kind"]
        field = f"{prefix}_ref"
        if banner_rules.needs_ref(kind) and not values[field] and field not in errors:
            _err(errors, field, "Choose where the button goes.")


# --- images -----------------------------------------------------------------------------------
def _process_images(data: BannerInput, errors: Errors) -> dict[str, BannerProcessed]:
    """Validate and re-encode the uploads before any lock (slow work stays outside the
    transaction)."""
    out: dict[str, BannerProcessed] = {}
    if data.slot not in Slot.values:
        return out
    for name, which in (("image", banner_rules.MAIN), ("image_mobile", banner_rules.PHONE)):
        file = getattr(data, name)
        if file is None:
            continue
        spec = banner_rules.IMAGE_SPECS[data.slot][which]
        try:
            validate_image_upload(file, max_bytes=settings.PRODUCT_IMAGE_MAX_BYTES)
            done = normalize_banner(
                file,
                max_side=spec.max_side,
                small_side=spec.small_side,
                max_pixels=settings.IMAGE_MAX_PIXELS,
                full_decode_max_pixels=banner_rules.BANNER_MAX_PIXELS,
            )
        except ValidationError as exc:
            errors[name] = [str(m) for m in exc.messages]
            continue
        except ImageRejected as exc:
            errors[name] = [str(exc)]
            continue
        problems, _warnings = banner_rules.image_problems(data.slot, which, done.width, done.height)
        if problems:
            errors[name] = problems
        else:
            out[name] = done
    return out


def _store(banner: Banner, field: str, content: bytes, new_files: list[Any]) -> None:
    current = getattr(banner, field)
    current.save("banner.webp", ContentFile(content), save=False)
    new_files.append((current.storage, current.name))


def _apply_images(
    banner: Banner,
    data: BannerInput,
    processed: dict[str, BannerProcessed],
    new_files: list[Any],
) -> list[str]:
    """Replace / remove the stored images; old files go after commit, new ones are tracked so a
    rollback removes them. Returns the changed field names."""
    changed: list[str] = []
    if (main := processed.get("image")) is not None:
        delete_files_on_commit([banner.image, banner.image_small])
        _store(banner, "image", main.main, new_files)
        if main.small is None:
            banner.image_small = None
        else:
            _store(banner, "image_small", main.small, new_files)
        banner.image_w, banner.image_h = main.width, main.height
        banner.image_luma = main.luma
        changed += ["image", "image_small", "image_w", "image_h", "image_luma"]
    phone = processed.get("image_mobile")
    if phone is not None:
        delete_files_on_commit([banner.image_mobile])
        _store(banner, "image_mobile", phone.main, new_files)
        banner.mobile_w, banner.mobile_h = phone.width, phone.height
        banner.mobile_luma = phone.luma
    elif data.remove_image_mobile and banner.image_mobile:
        delete_files_on_commit([banner.image_mobile])
        banner.image_mobile = None
        banner.mobile_w = banner.mobile_h = None
        banner.mobile_luma = []
    else:
        return changed
    return [*changed, "image_mobile", "mobile_w", "mobile_h", "mobile_luma"]


def _drop_files(files: list[Any]) -> None:
    for storage, name in files:
        with contextlib.suppress(Exception):  # best effort: the rollback matters more
            storage.delete(name)


# --- shared -----------------------------------------------------------------------------------
def _audit(actor: Any, action: str, banner: Banner, **data: Any) -> None:
    """One ActivityLog row (AC11): ids, slot, field names; never texts."""
    log_activity(
        f"content.banner.{action}",
        actor=None if actor is SYSTEM else actor,
        obj=banner,
        data={"banner_id": banner.pk, "slot": banner.slot, **data},
    )


def _lock(banner_id: int) -> Banner:
    try:
        return Banner.objects.select_for_update().get(pk=banner_id)
    except Banner.DoesNotExist:
        raise BannerNotFound() from None


def _ended(banner: Banner, now: datetime) -> bool:
    return (
        banner.status == BannerStatus.PUBLISHED
        and banner.ends_at is not None
        and banner.ends_at <= now
    )


def _same_minute(a: datetime | None, b: datetime | None) -> bool:
    """The editor's datetime-local field drops the seconds of a stored stamp."""
    if a is None or b is None:
        return a is b
    return a.replace(second=0, microsecond=0) == b.replace(second=0, microsecond=0)


def _window(
    data: BannerInput, banner: Banner, now: datetime, errors: Errors
) -> tuple[datetime | None, datetime | None]:
    """The dates an update stores. Published: a started start is locked (409), a past or empty
    start of a waiting one means now, a new end must be later than now."""
    start, end = data.starts_at, data.ends_at
    published = banner.status == BannerStatus.PUBLISHED
    if published and banner.starts_at is not None and banner.starts_at <= now:
        if start is not None and not _same_minute(start, banner.starts_at):
            raise BannerStateError("The start of a started banner cannot be changed.")
        start = banner.starts_at
    elif _same_minute(start, banner.starts_at):
        start = banner.starts_at
    elif published and (start is None or start < now):
        start = now
    if _same_minute(end, banner.ends_at):
        end = banner.ends_at
    elif published and end is not None and end <= now:
        _err(errors, "ends_at", "The end must be later than now. To stop it now, use End now.")
    if start is not None and end is not None and end <= start and "ends_at" not in errors:
        _err(errors, "ends_at", "The end must be later than the start.")
    return start, end


# --- writes -----------------------------------------------------------------------------------
def create_banner(*, actor: Any, data: BannerInput) -> Banner:
    """A new Draft. 422 `BannerInvalid`."""
    require_owner(actor)
    errors: Errors = {}
    if data.slot not in Slot.values:
        _err(errors, "slot", "Choose a place on the home page.")
    processed = _process_images(data, errors)
    new_files: list[Any] = []
    try:
        with transaction.atomic():
            who = require_owner(actor)
            values = _clean_scalars(data, errors)
            if data.starts_at and data.ends_at and data.ends_at <= data.starts_at:
                _err(errors, "ends_at", "The end must be later than the start.")
            if errors:
                raise BannerInvalid(errors)
            now = timezone.now()
            banner = Banner(
                slot=data.slot,
                starts_at=data.starts_at,
                ends_at=data.ends_at,
                created_by=who if getattr(who, "pk", None) else None,
                created_at=now,
                updated_at=now,
                **values,
            )
            _apply_images(banner, data, processed, new_files)
            banner.save()
            _audit(who, "created", banner)
            return banner
    except BaseException:
        _drop_files(new_files)
        raise


def update_banner(banner_id: int, *, actor: Any, loaded_at: datetime, data: BannerInput) -> Banner:
    """Edit. 409 when stale, ended or a started start moves; 422 `BannerInvalid`. Saving a
    published banner changes the site, so it must stay complete."""
    require_owner(actor)
    errors: Errors = {}
    processed = _process_images(data, errors)
    new_files: list[Any] = []
    try:
        with transaction.atomic():
            who = require_owner(actor)
            banner = _lock(banner_id)
            now = timezone.now()  # after the lock: a waiting edit must not use a stale clock
            if loaded_at != banner.updated_at:
                raise StaleBanner()
            if _ended(banner, now):
                raise BannerStateError("An ended banner cannot be edited. Duplicate it instead.")
            if data.slot != banner.slot:
                _err(errors, "slot", "The place of a banner cannot be changed.")
                raise BannerInvalid(errors)
            values = _clean_scalars(data, errors)
            values["starts_at"], values["ends_at"] = _window(data, banner, now, errors)
            if banner.status == BannerStatus.PUBLISHED:
                has_image = "image" in processed or bool(banner.image)
                _check_complete(values, has_image=has_image, errors=errors)
            if errors:
                raise BannerInvalid(errors)
            changed = [f for f, value in values.items() if getattr(banner, f) != value]
            for f in changed:
                setattr(banner, f, values[f])
            changed += _apply_images(banner, data, processed, new_files)
            if not changed:
                return banner
            banner.updated_at = now
            banner.save(update_fields=[*changed, "updated_at"])
            _audit(who, "updated", banner, fields=changed)
            return banner
    except BaseException:
        _drop_files(new_files)
        raise


def publish_banner(banner_id: int, *, actor: Any, loaded_at: datetime) -> Banner:
    """Draft -> published. An empty or past start becomes now. 409 not Draft / stale; 422 missing
    fields or an end that is not after both the start and now."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        banner = _lock(banner_id)
        now = timezone.now()
        if loaded_at != banner.updated_at:
            raise StaleBanner()
        if banner.status != BannerStatus.DRAFT:
            raise BannerStateError("Only a draft can be published.")
        errors: Errors = {}
        values = {
            f: getattr(banner, f)
            for f in ("headline_it", "cta_text_it", "cta_kind", "cta_ref", "cta2_kind",
                      "cta2_ref", "cta2_text_it")
        }  # fmt: skip
        _check_complete(values, has_image=bool(banner.image), errors=errors)
        start = banner.starts_at if banner.starts_at and banner.starts_at > now else now
        if banner.ends_at is not None and banner.ends_at <= start:
            _err(errors, "ends_at", "The end must be later than the start and later than now.")
        if errors:
            raise BannerInvalid(errors)
        banner.status = BannerStatus.PUBLISHED
        banner.starts_at = start
        banner.published_at = banner.published_at or now
        banner.updated_at = now
        banner.save(update_fields=["status", "starts_at", "published_at", "updated_at"])
        _audit(who, "published", banner)
        return banner


def end_banner(banner_id: int, *, actor: Any) -> Banner:
    """Live / Waiting -> ends now. 409 otherwise."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        banner = _lock(banner_id)
        now = timezone.now()
        if not banner_rules.in_window(banner, now) or banner.starts_at is None:
            raise BannerStateError("Only a banner that is running now can be ended.")
        # the DB requires end > start, even within one clock tick
        banner.ends_at = max(now, banner.starts_at + timedelta(microseconds=1))
        banner.updated_at = now
        banner.save(update_fields=["ends_at", "updated_at"])
        _audit(who, "ended", banner)
        return banner


def unpublish_banner(banner_id: int, *, actor: Any) -> Banner:
    """Scheduled -> Draft. 409 once it has started."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        banner = _lock(banner_id)
        now = timezone.now()
        if (
            banner.status != BannerStatus.PUBLISHED
            or banner.starts_at is None
            or banner.starts_at <= now
            or _ended(banner, now)
        ):
            raise BannerStateError("Only a scheduled banner can be unpublished.")
        banner.status = BannerStatus.DRAFT
        banner.updated_at = now
        banner.save(update_fields=["status", "updated_at"])
        _audit(who, "unpublished", banner)
        return banner


def duplicate_banner(banner_id: int, *, actor: Any) -> Banner:
    """A new Draft with the same content and its own copies of the files; no dates."""
    require_owner(actor)
    new_files: list[Any] = []
    try:
        with transaction.atomic():
            who = require_owner(actor)
            source = _lock(banner_id)
            now = timezone.now()
            skip = {"id", "status", "starts_at", "ends_at", "published_at", "created_by", *_FILES}
            copy = Banner(
                **{
                    f.attname: getattr(source, f.attname)
                    for f in Banner._meta.concrete_fields
                    if f.name not in skip
                }
            )
            limit = _max_length("name")
            copy.name = f"Copy of {source.name}"[:limit]
            copy.created_by = who if getattr(who, "pk", None) else None
            copy.created_at = copy.updated_at = now
            for field in _FILES:
                stored = getattr(source, field)
                if not stored:
                    continue
                # a file lost from disk leaves the copy without it, to be chosen again
                with contextlib.suppress(FileNotFoundError), stored.storage.open(stored.name) as f:
                    _store(copy, field, f.read(), new_files)
            if not copy.image:
                copy.image_w, copy.image_h, copy.image_luma = None, None, []
            if not copy.image_mobile:
                copy.mobile_w, copy.mobile_h, copy.mobile_luma = None, None, []
            copy.save()
            _audit(who, "duplicated", copy, source_id=source.pk)
            return copy
    except BaseException:
        _drop_files(new_files)
        raise


def delete_banner(banner_id: int, *, actor: Any) -> None:
    """Draft / Ended only (409 otherwise). The files go after commit."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        banner = _lock(banner_id)
        if banner.status != BannerStatus.DRAFT and not _ended(banner, timezone.now()):
            raise BannerStateError("End or unpublish the banner before deleting it.")
        _audit(who, "deleted", banner)
        delete_files_on_commit([banner.image, banner.image_small, banner.image_mobile])
        banner.delete()
