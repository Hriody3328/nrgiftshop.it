"""Pure banner rules (plan-009): derived status, live pick, links, image checks, readability.

No queries and no writes here; `in_window_q` only builds the filter the selectors use.
"""

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from urllib.parse import unquote, urlsplit

from django.db.models import Q

from .banner_models import Banner, BannerStatus, LinkKind, Position, Slot, Tone

# --- status and live pick ---------------------------------------------------------------------


def in_window_q(now: datetime) -> Q:
    """Published and `starts_at <= now < ends_at` (no end = open)."""
    return Q(status=BannerStatus.PUBLISHED, starts_at__lte=now) & (
        Q(ends_at__isnull=True) | Q(ends_at__gt=now)
    )


def in_window(b: Banner, now: datetime) -> bool:
    return (
        b.status == BannerStatus.PUBLISHED
        and b.starts_at is not None
        and b.starts_at <= now
        and (b.ends_at is None or now < b.ends_at)
    )


def pick_live(banners: Iterable[Banner], now: datetime) -> dict[str, Banner]:
    """Per slot the in-window banner with the latest start; on a tie the higher id. The selector
    `live_banners` is the same rule in SQL."""
    live: dict[str, Banner] = {}
    rows = [b for b in banners if in_window(b, now)]
    for b in sorted(rows, key=lambda b: (b.starts_at, b.pk)):
        live[b.slot] = b
    return live


def display_status(b: Banner, now: datetime, live_ids: Collection[int]) -> str:
    """ "draft" | "scheduled" | "live" | "waiting" | "ended"."""
    if b.status == BannerStatus.DRAFT:
        return "draft"
    if b.ends_at is not None and b.ends_at <= now:
        return "ended"
    if b.starts_at is not None and b.starts_at > now:
        return "scheduled"
    return "live" if b.pk in live_ids else "waiting"


# --- links ------------------------------------------------------------------------------------
TERM_KINDS = (LinkKind.CATEGORY, LinkKind.OCCASION, LinkKind.RECIPIENT)
MAX_PATH = 200
_SLUG = re.compile(r"[-\w]{1,80}", re.ASCII)  # the same shape the shop filter accepts
_PATH_PREFIXES = ("/it/", "/en/")
_BAD_PATH = "Enter a page of this site, starting with /it/ or /en/."


def needs_ref(kind: str) -> bool:
    return kind == LinkKind.PATH or kind in TERM_KINDS


def is_safe_path(path: str) -> bool:
    """A same-site storefront path: /it/ or /en/, short, nothing a browser reads differently."""
    if len(path) > MAX_PATH or not path.startswith(_PATH_PREFIXES):
        return False
    if "//" in path or "\\" in path or any(c.isspace() or not c.isprintable() for c in path):
        return False
    # "." / ".." segments (also percent-encoded) would let the browser leave the prefix
    route = unquote(path.split("?", 1)[0].split("#", 1)[0])
    return not any(part in (".", "..") for part in route.replace("\\", "/").split("/"))


def _clean_path(ref: str, site_host: str) -> str:
    """A full URL of this site is cut to its path (query and fragment kept)."""
    if ref.lower().startswith(("http://", "https://")) and site_host:
        try:
            parts = urlsplit(ref)
        except ValueError:
            raise ValueError(_BAD_PATH) from None
        if parts.netloc.lower() == site_host.lower() and not any(c in ref for c in "\t\r\n"):
            ref = ref[len(parts.scheme) + 3 + len(parts.netloc) :]
    if not is_safe_path(ref):
        raise ValueError(_BAD_PATH)
    return ref


def clean_link(kind: str, ref: str, *, site_host: str) -> str:
    """The `ref` to store for this kind ("" for kinds without one). ValueError(message)."""
    if kind not in LinkKind.values:
        raise ValueError("Choose where the button goes.")
    if kind == LinkKind.PATH:
        return _clean_path(ref, site_host)
    if kind in TERM_KINDS:
        slug = ref.lower()
        if not _SLUG.fullmatch(slug):
            raise ValueError("Choose an entry from the list.")
        return slug
    return ""


# --- images -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class ImageSpec:
    min_w: int
    min_h: int
    rec_w: int
    rec_h: int
    ratio_min: float
    ratio_max: float
    max_side: int
    small_side: int | None


MAIN = "main"
PHONE = "phone"
# a PNG / WebP / GIF is decoded in full (only JPEG shrinks first), so it gets a lower cap than
# IMAGE_MAX_PIXELS; a JPEG keeps the general cap (a 24-50 MP phone photo is fine)
BANNER_MAX_PIXELS = 16_000_000
_HERO = {
    MAIN: ImageSpec(1200, 400, 1920, 800, 1.6, 3.2, 1920, 960),
    PHONE: ImageSpec(600, 600, 1080, 1350, 0.6, 1.25, 1080, None),
}
_PROMO = {
    MAIN: ImageSpec(800, 480, 1200, 760, 1.3, 2.0, 1200, 720),
    PHONE: ImageSpec(600, 400, 900, 700, 0.9, 1.6, 900, None),
}
IMAGE_SPECS: dict[str, dict[str, ImageSpec]] = {
    Slot.HERO: _HERO,
    Slot.PROMO_A: _PROMO,
    Slot.PROMO_B: _PROMO,
}


def image_problems(slot: str, which: str, w: int, h: int) -> tuple[list[str], list[str]]:
    """(errors, warnings) for a source image of w x h; `which` is "main" or "phone"."""
    spec = IMAGE_SPECS[slot][which]
    if w < spec.min_w or h < spec.min_h:
        return (
            [f"The image is too small: {w}x{h}. At least {spec.min_w}x{spec.min_h} is needed."],
            [],
        )
    warnings = []
    if w < spec.rec_w or h < spec.rec_h:
        warnings.append(
            f"The image may look soft: {w}x{h}. Recommended: {spec.rec_w}x{spec.rec_h}."
        )
    if not spec.ratio_min <= w / h <= spec.ratio_max:
        warnings.append(
            f"The shape does not fit well and will be cropped. "
            f"Recommended: {spec.rec_w}x{spec.rec_h}."
        )
    return [], warnings


# --- readability ------------------------------------------------------------------------------
LIGHT_TEXT_MAX = 170  # mean luma above this hides light text
DARK_TEXT_MIN = 90  # mean luma below this hides dark text
_COLUMN = {Position.LEFT: 0, Position.CENTER: 1, Position.RIGHT: 2}
# The veil over the photo (static/storefront/css/banners.css, pages.css .promo::after): the
# weakest alpha under the text and the veil's own luma, per (hero|promo, tone, desktop|phone).
# The text is judged on the blend the visitor sees, not on the bare photo. With today's veils no
# photo makes the text hard to read; a lighter veil in the CSS must be copied here.
VEILS: dict[tuple[str, str, str], tuple[float, int]] = {
    ("hero", Tone.LIGHT, "desktop"): (0.80, 42),  # brand red rgba(134, 17, 22, .80+)
    ("hero", Tone.DARK, "desktop"): (0.88, 240),  # cream rgba(246, 239, 224, .88+)
    ("hero", Tone.LIGHT, "phone"): (0.60, 42),
    ("hero", Tone.DARK, "phone"): (0.74, 240),
    ("promo", Tone.LIGHT, "desktop"): (0.55, 12),  # rgba(20, 10, 8, .55+) over the lower 2 rows
    ("promo", Tone.DARK, "desktop"): (0.82, 240),
    ("promo", Tone.LIGHT, "phone"): (0.55, 12),
    ("promo", Tone.DARK, "phone"): (0.82, 240),
}


def _hard_to_read(tone: str, cells: Sequence[int], *, slot: str, view: str) -> bool:
    alpha, veil = VEILS.get(("hero" if slot == Slot.HERO else "promo", tone, view), (0.0, 0))
    mean = sum(alpha * veil + (1 - alpha) * cell for cell in cells) / len(cells)
    return mean > LIGHT_TEXT_MAX if tone == Tone.LIGHT else mean < DARK_TEXT_MIN


def readability(
    *,
    slot: str,
    position: str,
    tone: str,
    luma: Sequence[int] | None,
    mobile_luma: Sequence[int] | None = None,
    forced_left: bool = False,
) -> list[str]:
    """Warnings from the stored 3x3 luma grids (row by row).

    Desktop: the column under the text (hero: 3 rows; promo: the lower 2). Phones: all cells of
    the phone image, or of the desktop one when `mobile_luma` is None. `forced_left`: an offer
    card takes the right side of the desktop hero, so its text is on the left. A grid that is not
    9 long (e.g. `[]` = a chosen, unsaved image) is not judged."""
    zone = "bright where the light text sits" if tone == Tone.LIGHT else "dark under the dark text"
    out = []
    if luma and len(luma) == 9:
        rows = (0, 1, 2) if slot == Slot.HERO else (1, 2)
        column = _COLUMN.get(Position(position), 0) if position in Position.values else 0
        if forced_left and slot == Slot.HERO:
            column = _COLUMN[Position.LEFT]
        cells = [luma[row * 3 + column] for row in rows]
        if _hard_to_read(tone, cells, slot=slot, view="desktop"):
            out.append(f"Text may be hard to read on desktop: the image is {zone}.")
    phone = luma if mobile_luma is None else mobile_luma
    if phone and len(phone) == 9 and _hard_to_read(tone, phone, slot=slot, view="phone"):
        out.append(f"Text may be hard to read on phones: the image is {zone}.")
    return out


def image_warnings(
    banner: Banner,
    *,
    pending: bool = False,
    pending_size: tuple[int, int] | None = None,
    pending_phone: bool = False,
    pending_phone_size: tuple[int, int] | None = None,
    forced_left: bool = False,
) -> tuple[list[str], list[str]]:
    """(errors, warnings) of the images and of the text over them. `pending*` = a chosen, unsaved
    file: its size is judged, its brightness only when saved."""
    errors: list[str] = []
    warnings: list[str] = []
    main = pending_size
    if not pending and banner.image and banner.image_w and banner.image_h:
        main = (banner.image_w, banner.image_h)
    phone = pending_phone_size
    if not pending_phone and banner.image_mobile and banner.mobile_w and banner.mobile_h:
        phone = (banner.mobile_w, banner.mobile_h)
    for size, which, prefix in ((main, MAIN, ""), (phone, PHONE, "Phone image: ")):
        if size:
            bad, soft = image_problems(banner.slot, which, *size)
            errors += [prefix + m for m in bad]
            warnings += [prefix + m for m in soft]
    luma = [] if pending or not banner.image else banner.image_luma
    mobile_luma = [] if pending_phone else (banner.mobile_luma if banner.image_mobile else None)
    warnings += readability(
        slot=banner.slot,
        position=banner.position,
        tone=banner.tone,
        luma=luma,
        mobile_luma=mobile_luma,
        forced_left=forced_left,
    )
    return errors, warnings


# --- built-in default -------------------------------------------------------------------------
GIFT_BOX_SLUG = "box-regalo"  # the category the built-in hero and left promo link to


class _Category(Protocol):
    @property
    def slug(self) -> str: ...
    @property
    def count(self) -> int: ...


def gift_box[C: _Category](categories: Iterable[C]) -> C | None:
    """The gift box category when it exists and has public products."""
    return next((c for c in categories if c.slug == GIFT_BOX_SLUG and c.count), None)
