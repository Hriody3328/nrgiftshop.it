"""Offer writes (plan-010 OF3-OF6, OF22, OF23, OF28-OF30, A1, A2, A12, A13, A16, A19):
create, update, end now, delete, duplicate.

Owner-only, re-checked on a fresh actor inside the transaction. Lock order (A1): the Offer row,
then ONLY this offer's `OfferLine` rows in one `select_for_update().order_by("pk")`; never another
offer's lines and never stock or order rows. The overlap check is a plain read that names the
clashing offer; the two exclusion constraints are the net (IntegrityError -> the same error).
Every UPDATE on `OfferLine` comes after that locking SELECT.

Field errors travel in `ValidationFailed.errors` (field name -> messages, 422). Line errors use the
form's field names: `v<variant_id>_on` (the variant cannot be on an offer / clashes with another
offer / cannot be removed), `v<variant_id>_qty` (offer qty), `p<product_id>_value` (the
discount type or value of the product block), `lines` (no line at all), and the offer fields
`title_it`, `slug`, `starts_at`, `ends_at`, `priority`, `max_qty_per_order`, `banner_desktop`,
`banner_mobile`.
"""

import contextlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import IO, Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_noop

from apps.accounts.actors import SYSTEM
from apps.audit.services import log_activity
from apps.catalogue.models import Variant
from apps.catalogue.services._common import delete_files_on_commit
from apps.core.imaging import ImageRejected, Processed, normalize_image
from apps.core.uploads import validate_image_upload
from apps.stock.selectors.stock import available_for

from .. import offer_rules
from ..errors import (
    Msg,
    OfferLockedField,
    OfferNotFound,
    OfferStateError,
    StaleOffer,
    ValidationFailed,
)
from ..offer_models import (
    MAX_DISCOUNT_VALUE,
    SLUG_PATTERN,
    DiscountType,
    Offer,
    OfferLine,
    OfferUse,
)
from ._common import require_owner

SLUG_RE = re.compile(SLUG_PATTERN)
BANNER_FIELDS = (("banner_desktop", 1600), ("banner_mobile", 1000))  # field, max side (px)
_SCALARS = (
    "slug", "title_it", "title_en", "subtitle_it", "subtitle_en", "starts_at", "ends_at",
    "priority", "max_qty_per_order", "hide_when_sold_out",
)  # fmt: skip
_PRICING_SCALARS = ("max_qty_per_order", "starts_at", "ends_at")  # A12: they move every line stamp
_LINE_FIELDS = ("discount_type", "value", "offer_qty")


@dataclass(frozen=True)
class LineInput:
    variant_id: int
    discount_type: str  # "pct" | "amount" | "fixed"
    value: Decimal
    offer_qty: int


@dataclass(frozen=True)
class OfferInput:
    """Everything the owner form posts. `starts_at=None` means "now" (create) or "keep" (edit).
    `ends_at` is required. A blank `slug` is generated on create and kept on edit; `banner_*` is a
    new upload; `remove_banner_*` drops the stored image."""

    title_it: str
    ends_at: datetime | None
    title_en: str = ""
    starts_at: datetime | None = None
    slug: str = ""
    subtitle_it: str = ""
    subtitle_en: str = ""
    priority: int = 0
    max_qty_per_order: int | None = None
    hide_when_sold_out: bool = False
    lines: tuple[LineInput, ...] = field(default_factory=tuple)
    banner_desktop: IO[bytes] | None = None
    banner_mobile: IO[bytes] | None = None
    remove_banner_desktop: bool = False
    remove_banner_mobile: bool = False


Errors = dict[str, list[str]]


def _err(errors: Errors, name: str, text: str) -> None:
    errors.setdefault(name, []).append(text)


def _same_minute(a: datetime | None, b: datetime | None) -> bool:
    """Forms post minutes: a stored time with seconds equals the form's rounded value."""
    if a is None or b is None:
        return a is b
    return a.replace(second=0, microsecond=0) == b.replace(second=0, microsecond=0)


def _local_date(value: datetime) -> str:
    return timezone.localtime(value).strftime("%d/%m")


def _variant_name(variant: Variant) -> str:
    values = [v.value_it for v in (variant.value1, variant.value2) if v is not None]
    name = variant.product.name_it
    return f"{name} ({' / '.join(values)})" if values else name


# --- validation ------------------------------------------------------------------------------
def _int_in(value: Any, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def _clean_scalars(
    data: OfferInput, errors: Errors, *, now: datetime, existing: Offer | None
) -> dict[str, Any]:
    title_it = (data.title_it or "").strip()
    title_en = (data.title_en or "").strip() or title_it
    if not title_it or len(title_it) > 120 or len(title_en) > 120:
        _err(errors, "title_it", Msg(gettext_noop("Enter a title of up to 120 characters.")))
    for name in ("subtitle_it", "subtitle_en"):
        if len(getattr(data, name) or "") > 160:
            _err(errors, name, Msg(gettext_noop("At most 160 characters.")))
    priority = _int_in(data.priority, -32768, 32767)
    if priority is None:
        _err(errors, "priority", Msg(gettext_noop("Enter a whole number.")))
    maximum = data.max_qty_per_order
    if maximum is not None and _int_in(maximum, 1, 2**31 - 1) is None:
        _err(errors, "max_qty_per_order", Msg(gettext_noop("Enter a whole number of 1 or more.")))
    started = existing is not None and existing.starts_at <= now
    if existing is None:
        starts_at = data.starts_at or now
        if starts_at < now:
            starts_at = now  # "start now": a past start only means it runs from this moment
    elif data.starts_at is None or _same_minute(data.starts_at, existing.starts_at):
        starts_at = existing.starts_at
    elif started:
        raise OfferLockedField(("starts_at",))  # OF22
    else:
        starts_at = max(data.starts_at, now)
    ends_at = data.ends_at
    if ends_at is None:
        _err(errors, "ends_at", Msg(gettext_noop("This field is required.")))
    elif existing is not None and _same_minute(ends_at, existing.ends_at):
        ends_at = existing.ends_at
    elif ends_at <= now:
        _err(errors, "ends_at", Msg(gettext_noop("The end must be in the future: use End now.")))
    if ends_at is not None and ends_at <= starts_at:
        _err(errors, "ends_at", Msg(gettext_noop("The end must be after the start.")))
    slug = (data.slug or "").strip().lower()
    if existing is not None and (not slug or slug == existing.slug):
        slug = existing.slug
    elif existing is not None and started:
        raise OfferLockedField(("slug",))
    elif slug and (len(slug) > 60 or not SLUG_RE.match(slug)):
        _err(errors, "slug", Msg(gettext_noop("Use lowercase letters, digits and hyphens.")))
    return {
        "slug": slug, "title_it": title_it, "title_en": title_en,
        "subtitle_it": (data.subtitle_it or "").strip(),
        "subtitle_en": (data.subtitle_en or "").strip(), "starts_at": starts_at,
        "ends_at": ends_at, "priority": priority, "max_qty_per_order": maximum,
        "hide_when_sold_out": bool(data.hide_when_sold_out),
    }  # fmt: skip


def _unique_slug(base: str) -> str:
    stem = (slugify(base)[:50] or "offer").strip("-") or "offer"
    slug, n = stem, 1
    while Offer.objects.filter(slug=slug).exists():
        n += 1
        slug = f"{stem}-{n}"
    return slug


@dataclass(frozen=True)
class _Plan:
    """One validated line: the input plus the values the row needs."""

    variant: Variant
    discount_type: str
    value: Decimal
    offer_qty: int


def _clean_lines(
    lines: Iterable[LineInput],
    errors: Errors,
    *,
    existing: dict[int, OfferLine],
) -> list[_Plan]:
    """OF3, OF4, A2 per line. `existing` maps variant id -> the offer's current line (edit)."""
    wanted = list(lines)
    ids = [ln.variant_id for ln in wanted]
    if not wanted:
        _err(errors, "lines", Msg(gettext_noop("Add at least one product to the offer.")))
        return []
    if len(set(ids)) != len(ids):
        _err(errors, "lines", Msg(gettext_noop("A variant can be in the offer only once.")))
        return []
    variants = {
        v.pk: v
        for v in Variant.objects.filter(pk__in=ids).select_related("product", "value1", "value2")
    }
    stock = available_for(ids)
    plans: list[_Plan] = []
    for ln in wanted:
        variant = variants.get(ln.variant_id)
        key = f"v{ln.variant_id}"
        current = existing.get(ln.variant_id)
        if variant is None:
            _err(
                errors, f"{key}_on", Msg(gettext_noop("Choose active variants that have a price."))
            )
            continue
        name = _variant_name(variant)
        block = f"p{variant.product_id}_value"
        try:
            value = Decimal(str(ln.value)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            _err(errors, block, Msg(gettext_noop("Enter a valid amount.")))
            continue
        if not value.is_finite():
            _err(errors, block, Msg(gettext_noop("Enter a valid amount.")))
            continue
        # An existing line that keeps its discount is only held to the qty rules: its variant may
        # have been deactivated or re-priced since (the offer must stay editable).
        unchanged = (
            current is not None
            and ln.discount_type == current.discount_type
            and value == current.value
        )
        if not unchanged and (not variant.active or variant.price is None):
            _err(
                errors, f"{key}_on", Msg(gettext_noop("Choose active variants that have a price."))
            )
            continue
        if ln.discount_type not in DiscountType.values:
            _err(errors, block, Msg(gettext_noop("Choose a valid discount type.")))
            continue
        if not 0 < value < MAX_DISCOUNT_VALUE or offer_rules.value_problem(ln.discount_type, value):
            _err(errors, block, Msg(gettext_noop("Enter a valid discount.")))
            continue
        if not unchanged and variant.price is not None:
            offered = offer_rules.offer_price(variant.price, ln.discount_type, value)
            if not offer_rules.usable(variant.price, offered):
                text = gettext_noop("%(name)s: the offer price must be below the normal price.")
                _err(errors, block, Msg(text, name=name))
                continue
        qty = _int_in(ln.offer_qty, 1, 2**31 - 1)
        available = stock.get(ln.variant_id, 0)
        if qty is None:
            _err(errors, f"{key}_qty", Msg(gettext_noop("Enter a whole number of 1 or more.")))
            continue
        if current is None:
            if qty > available:
                _err(
                    errors, f"{key}_qty",
                    Msg(gettext_noop("%(name)s: only %(n)s in stock."), name=name, n=available),
                )  # fmt: skip
                continue
        else:
            used = current.reserved_qty + current.sold_qty
            if qty < used:
                text = gettext_noop("%(name)s: %(n)s already reserved or sold.")
                _err(errors, f"{key}_qty", Msg(text, name=name, n=used))
                continue
            if qty > current.offer_qty and qty - used > available:  # A2
                _err(
                    errors, f"{key}_qty",
                    Msg(gettext_noop("%(name)s: only %(n)s in stock."), name=name, n=available),
                )  # fmt: skip
                continue
        plans.append(_Plan(variant, ln.discount_type, value, qty))
    return plans


def _overlap_errors(
    plans: Iterable[_Plan], windows: dict[int, tuple[datetime, datetime]], own_offer_id: int | None
) -> Errors:
    """OF5 / A4 as a plain read: for each plan the first other offer whose window overlaps the
    line's window on the same variant or the same product. `windows` is variant id -> (start,
    end) of the line as it will be saved."""
    plans = list(plans)
    errors: Errors = {}
    if not plans:
        return errors
    others = OfferLine.objects.all()
    if own_offer_id is not None:
        others = others.exclude(offer_id=own_offer_id)
    rows = list(
        others.filter(
            Q(variant_id__in=[p.variant.pk for p in plans])
            | Q(product_id__in={p.variant.product_id for p in plans}),
            starts_at__lt=max(end for _s, end in windows.values()),
            ends_at__gt=min(start for start, _e in windows.values()),
        )
        .values("variant_id", "product_id", "starts_at", "ends_at", "offer__title_en")
        .order_by("starts_at")
    )
    for plan in plans:
        start, end = windows[plan.variant.pk]
        for row in rows:
            if row["starts_at"] >= end or row["ends_at"] <= start:
                continue
            same_variant = row["variant_id"] == plan.variant.pk
            if not same_variant and row["product_id"] != plan.variant.product_id:
                continue
            text = (
                gettext_noop("%(name)s is already in %(offer)s until %(date)s.")
                if same_variant
                else gettext_noop("This product is already in %(offer)s until %(date)s: %(name)s.")
            )
            _err(
                errors, f"v{plan.variant.pk}_on",
                Msg(text, name=_variant_name(plan.variant), offer=row["offer__title_en"],
                    date=_local_date(row["ends_at"])),
            )  # fmt: skip
            break
    return errors


def _overlap_or_generic(
    plans: list[_Plan], windows: dict[int, tuple[datetime, datetime]], own_offer_id: int | None
) -> ValidationFailed:
    """After an IntegrityError from the exclusion constraints: the same friendly error."""
    errors = _overlap_errors(plans, windows, own_offer_id)
    if not errors:
        errors = {
            "lines": [Msg(gettext_noop("A product in this offer is already in another offer."))]
        }
    return ValidationFailed(errors=errors)


# --- banners ---------------------------------------------------------------------------------
def _process_banners(data: OfferInput) -> dict[str, Processed]:
    """Validate and re-encode the uploads before any lock (slow work stays outside the
    transaction); every problem is reported at once."""
    out: dict[str, Processed] = {}
    errors: Errors = {}
    for name, side in BANNER_FIELDS:
        file = getattr(data, name)
        if file is None:
            continue
        try:
            validate_image_upload(file, max_bytes=settings.PRODUCT_IMAGE_MAX_BYTES)
            out[name] = normalize_image(file, max_side=side, max_pixels=settings.IMAGE_MAX_PIXELS)
        except ValidationError as exc:
            errors[name] = [str(m) for m in exc.messages]
        except ImageRejected as exc:
            errors[name] = [str(exc)]
    if errors:
        raise ValidationFailed(errors=errors)
    return out


def _apply_banners(
    offer: Offer, data: OfferInput, processed: dict[str, Processed], new_files: list[Any]
) -> list[str]:
    """Replace / remove the stored images; old files go after commit (A16), new ones are tracked
    so a rollback removes them. Returns the changed field names."""
    changed: list[str] = []
    for name, _side in BANNER_FIELDS:
        current = getattr(offer, name)
        if name in processed:
            delete_files_on_commit([current])
            current.save("banner.webp", ContentFile(processed[name].main), save=False)
            new_files.append((current.storage, current.name))
            changed.append(name)
        elif getattr(data, f"remove_{name}") and current:
            delete_files_on_commit([current])
            setattr(offer, name, None)
            changed.append(name)
    return changed


def _drop_files(files: list[Any]) -> None:
    for storage, name in files:
        with contextlib.suppress(Exception):  # best effort: the rollback matters more
            storage.delete(name)


# --- audit -----------------------------------------------------------------------------------
def _audit(actor: Any, action: str, offer: Offer, **data: Any) -> None:
    """One ActivityLog row (OF29): ids, slug, field names, line count; never customer data."""
    log_activity(
        action,
        actor=None if actor is SYSTEM else actor,
        obj=offer,
        data={"offer_id": offer.pk, "slug": offer.slug, **data},
    )


# --- writes ----------------------------------------------------------------------------------
def create_offer(*, actor: Any, data: OfferInput) -> Offer:
    require_owner(actor, "Creating an offer")
    processed = _process_banners(data)
    new_files: list[Any] = []
    try:
        with transaction.atomic():
            who = require_owner(actor, "Creating an offer")
            now = timezone.now()
            errors: Errors = {}
            scalars = _clean_scalars(data, errors, now=now, existing=None)
            plans = _clean_lines(data.lines, errors, existing={})
            if scalars["slug"]:
                if Offer.objects.filter(slug=scalars["slug"]).exists():
                    _err(errors, "slug", Msg(gettext_noop("This slug is already in use.")))
            elif scalars["title_it"]:
                scalars["slug"] = _unique_slug(scalars["title_en"] or scalars["title_it"])
            windows: dict[int, tuple[datetime, datetime]] = {}
            if scalars["ends_at"] is not None and not errors:
                windows = {p.variant.pk: (scalars["starts_at"], scalars["ends_at"]) for p in plans}
                errors.update(_overlap_errors(plans, windows, None))
            if errors:
                raise ValidationFailed(errors=errors)
            offer = Offer(
                **scalars,
                created_by=who if getattr(who, "pk", None) else None,
                created_at=now,
                updated_at=now,
            )
            _apply_banners(offer, data, processed, new_files)
            try:
                with transaction.atomic():
                    offer.save()
            except IntegrityError:
                raise ValidationFailed(
                    errors={"slug": [Msg(gettext_noop("This slug is already in use."))]}
                ) from None
            try:
                with transaction.atomic():
                    OfferLine.objects.bulk_create(
                        _new_line(offer, p, scalars["starts_at"], now) for p in plans
                    )
            except IntegrityError:
                raise _overlap_or_generic(plans, windows, offer.pk) from None
            _audit(who, "marketing.offer.created", offer, lines=len(plans))
            return offer
    except BaseException:
        _drop_files(new_files)
        raise


def _new_line(offer: Offer, plan: _Plan, starts_at: datetime, now: datetime) -> OfferLine:
    return OfferLine(
        offer=offer,
        variant=plan.variant,
        product_id=plan.variant.product_id,
        discount_type=plan.discount_type,
        value=plan.value,
        offer_qty=plan.offer_qty,
        starts_at=starts_at,
        ends_at=offer.ends_at,
        updated_at=now,
    )


def _lock(offer_id: int) -> tuple[Offer, dict[int, OfferLine]]:
    """A1: the Offer row, then its own lines by pk. Returns the offer and its lines by variant."""
    try:
        offer = Offer.objects.select_for_update().get(pk=offer_id)
    except Offer.DoesNotExist:
        raise OfferNotFound() from None
    lines = OfferLine.objects.select_for_update().filter(offer=offer).order_by("pk")
    return offer, {line.variant_id: line for line in lines}


def update_offer(offer_id: int, *, actor: Any, loaded_at: datetime, data: OfferInput) -> Offer:
    """Edit (OF22). Under the locks: stale guard (`loaded_at` must equal `updated_at`, 409), an
    ended offer is read-only (409), `starts_at` and the slug are locked once started (409), qty
    rules A2, a line with orders cannot go (422), overlaps (422)."""
    require_owner(actor, "Editing an offer")
    processed = _process_banners(data)
    new_files: list[Any] = []
    try:
        with transaction.atomic():
            who = require_owner(actor, "Editing an offer")
            offer, current = _lock(offer_id)
            now = timezone.now()  # after the lock: a waiting edit must not use a stale clock
            if loaded_at != offer.updated_at:
                raise StaleOffer()
            if offer.ends_at <= now:
                raise OfferStateError(Msg(gettext_noop("An ended offer cannot be edited.")))
            started = offer.starts_at <= now
            errors: Errors = {}
            scalars = _clean_scalars(data, errors, now=now, existing=offer)
            plans = _clean_lines(data.lines, errors, existing=current)
            kept = {ln.variant_id for ln in data.lines}  # as posted, not as validated
            removed = [line for vid, line in current.items() if vid not in kept]
            if removed:
                used = set(
                    OfferUse.objects.filter(offer_line__in=removed)
                    .values_list("offer_line__variant_id", flat=True)
                    .distinct()
                )
                for vid in used:
                    text = gettext_noop("A line with orders cannot be removed: lower its qty.")
                    _err(errors, f"v{vid}_on", Msg(text))
            if errors:
                raise ValidationFailed(errors=errors)
            new_start, new_end = scalars["starts_at"], scalars["ends_at"]
            windows: dict[int, tuple[datetime, datetime]] = {}
            for p in plans:
                line = current.get(p.variant.pk)
                if line is None:  # A13: a line added to a started offer starts now
                    windows[p.variant.pk] = (now if started else new_start, new_end)
                else:
                    windows[p.variant.pk] = (new_start if not started else line.starts_at, new_end)
            clash = _overlap_errors(plans, windows, offer.pk)
            if clash:
                raise ValidationFailed(errors=clash)

            offer_changed = [f for f in _SCALARS if getattr(offer, f) != scalars[f]]
            changed_lines: list[OfferLine] = []
            for p in plans:
                line = current.get(p.variant.pk)
                if line is not None and any(
                    getattr(line, f) != getattr(p, f) for f in _LINE_FIELDS
                ):
                    changed_lines.append(line)
            added = [p for p in plans if p.variant.pk not in current]
            line_edit = bool(changed_lines)
            restamp = line_edit or any(f in _PRICING_SCALARS for f in offer_changed)
            for f in offer_changed:
                setattr(offer, f, scalars[f])
            banners = _apply_banners(offer, data, processed, new_files)
            if not (offer_changed or banners or restamp or added or removed):
                return offer
            offer.updated_at = now
            try:
                with transaction.atomic():
                    offer.save(update_fields=[*offer_changed, *banners, "updated_at"])
            except IntegrityError:
                raise ValidationFailed(
                    errors={"slug": [Msg(gettext_noop("This slug is already in use."))]}
                ) from None
            by_variant = {p.variant.pk: p for p in plans}
            try:
                with transaction.atomic():
                    for line in removed:
                        line.delete()
                    for vid, line in current.items():
                        plan = by_variant.get(vid)
                        if plan is None:
                            continue
                        fields: list[str] = []
                        for f in _LINE_FIELDS:
                            if getattr(line, f) != getattr(plan, f):
                                setattr(line, f, getattr(plan, f))
                                fields.append(f)
                        if line.starts_at != windows[vid][0]:
                            line.starts_at = windows[vid][0]
                            fields.append("starts_at")
                        if line.ends_at != new_end:
                            line.ends_at = new_end
                            fields.append("ends_at")
                        if restamp:  # A12: every line of the offer, in this locked transaction
                            line.updated_at = now
                            fields.append("updated_at")
                        if fields:
                            line.save(update_fields=fields)
                    OfferLine.objects.bulk_create(
                        _new_line(offer, p, windows[p.variant.pk][0], now) for p in added
                    )
            except IntegrityError:
                raise _overlap_or_generic(plans, windows, offer.pk) from None
            _audit(
                who, "marketing.offer.updated", offer,
                fields=[*offer_changed, *banners], lines=len(plans),
            )  # fmt: skip
            return offer
    except BaseException:
        _drop_files(new_files)
        raise


def end_now(offer_id: int, *, actor: Any) -> Offer:
    """OF23: `ends_at = now` on the offer and its lines. Refused (409) before the start (delete or
    edit instead) and after the end."""
    require_owner(actor, "Ending an offer")
    with transaction.atomic():
        who = require_owner(actor, "Ending an offer")
        offer, lines = _lock(offer_id)
        now = timezone.now()
        if now <= offer.starts_at:
            raise OfferStateError(
                Msg(gettext_noop("This offer has not started yet: delete or edit it instead."))
            )
        if offer.ends_at <= now:
            raise OfferStateError(Msg(gettext_noop("This offer has already ended.")))
        offer.ends_at = now
        offer.updated_at = now
        offer.save(update_fields=["ends_at", "updated_at"])
        for line in lines.values():  # A12: the stamp moves, so carts and open pages re-price
            line.ends_at = now
            line.updated_at = now
            line.save(update_fields=["ends_at", "updated_at"])
        _audit(who, "marketing.offer.ended", offer, lines=len(lines))
        return offer


def delete_offer(offer_id: int, *, actor: Any) -> None:
    """OF23 / A19: only a Scheduled offer without uses. Re-checked after the locks."""
    require_owner(actor, "Deleting an offer")
    with transaction.atomic():
        who = require_owner(actor, "Deleting an offer")
        offer, lines = _lock(offer_id)
        now = timezone.now()
        if offer.starts_at <= now:
            raise OfferStateError(Msg(gettext_noop("A started offer cannot be deleted.")))
        if OfferUse.objects.filter(offer_line__offer_id=offer.pk).exists():
            raise OfferStateError(Msg(gettext_noop("An offer with orders cannot be deleted.")))
        _audit(who, "marketing.offer.deleted", offer, lines=len(lines))
        delete_files_on_commit([offer.banner_desktop, offer.banner_mobile])
        offer.delete()


def duplicate_input(offer_id: int) -> OfferInput:
    """`new?from=<id>` (OF23): the offer's texts and lines with the dates empty. Banner images
    are not copied."""
    offer = Offer.objects.filter(pk=offer_id).first()
    if offer is None:
        raise OfferNotFound()
    return OfferInput(
        title_it=offer.title_it,
        title_en=offer.title_en,
        subtitle_it=offer.subtitle_it,
        subtitle_en=offer.subtitle_en,
        starts_at=None,
        ends_at=None,
        priority=offer.priority,
        max_qty_per_order=offer.max_qty_per_order,
        hide_when_sold_out=offer.hide_when_sold_out,
        lines=tuple(
            LineInput(v, t, val, qty)
            for v, t, val, qty in offer.lines.order_by("pk").values_list(
                "variant_id", "discount_type", "value", "offer_qty"
            )
        ),
    )
