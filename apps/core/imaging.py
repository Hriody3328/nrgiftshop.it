"""Re-encode uploaded images: content check, pixel limit, EXIF stripped, WebP output.

Re-encoding drops EXIF (including GPS) and neutralises polyglot files. The pixel limit is
checked from the header BEFORE the image is decoded (Pillow's own limit is ~89 MP).
"""

import io
import struct
import warnings
from dataclasses import dataclass
from typing import IO

from django.utils.translation import gettext_noop
from PIL import Image, ImageOps

from .uploads import sniff_image_type

THUMB_SIZE = (480, 600)
_ALLOWED_FORMATS = {"JPEG", "MPO", "PNG", "GIF", "WEBP"}  # MPO: multi-picture phone JPEGs
# MPO has no plugin id of its own: the JPEG opener returns an MPO image for those files.
_OPEN_WITH = ["JPEG", "PNG", "WEBP", "GIF"]
_DRAFT_SIZE = (3200, 3200)  # a JPEG is decoded at 1/2, 1/4 or 1/8 scale while still >= this
WEBP_QUALITY = 82


class ImageRejected(ValueError):
    """The file is not an acceptable image."""


@dataclass(frozen=True)
class Processed:
    main: bytes
    thumb: bytes
    width: int
    height: int


@dataclass(frozen=True)
class BannerProcessed:
    main: bytes
    small: bytes | None
    width: int  # of the source, after the camera rotation
    height: int
    luma: list[int]  # mean brightness of a 3 x 3 grid, row by row (0-255)


def _open(file: IO[bytes], max_pixels: int) -> Image.Image:
    file.seek(0)
    if sniff_image_type(file.read(16)) is None:
        raise ImageRejected(gettext_noop("Only JPEG, PNG, GIF and WebP images are allowed."))
    file.seek(0)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img = Image.open(file, formats=_OPEN_WITH)  # lazy: header only
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageRejected(gettext_noop("The file is not a readable image.")) from exc
    if img.format not in _ALLOWED_FORMATS:
        raise ImageRejected(gettext_noop("Only JPEG, PNG, GIF and WebP images are allowed."))
    width, height = img.size
    if width < 1 or height < 1 or width * height > max_pixels:
        raise ImageRejected(gettext_noop("The image has too many pixels."))
    return img


def _encode(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="WEBP", quality=WEBP_QUALITY, method=4)  # no exif= : metadata dropped
    return out.getvalue()


def normalize_image(file: IO[bytes], *, max_side: int, max_pixels: int) -> Processed:
    """Return the main WebP (long side <= max_side) and a 480 x 600 card thumb."""
    img = _open(file, max_pixels)
    try:
        img.seek(0)  # MPO: the first picture only (the others are previews)
        if img.format in ("JPEG", "MPO"):
            img.draft(img.mode, _DRAFT_SIZE)  # cheaper decode of huge photos; only ever shrinks
        img = ImageOps.exif_transpose(img)  # decodes; applies the camera rotation
        has_alpha = img.mode in ("RGBA", "LA") or "transparency" in img.info
        img = img.convert("RGBA" if has_alpha else "RGB")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageRejected(gettext_noop("The file is not a readable image.")) from exc
    img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)  # only ever shrinks
    thumb = ImageOps.fit(img, THUMB_SIZE, method=Image.Resampling.LANCZOS)
    return Processed(main=_encode(img), thumb=_encode(thumb), width=img.width, height=img.height)


def normalize_banner(
    file: IO[bytes],
    *,
    max_side: int,
    small_side: int | None,
    max_pixels: int,
    full_decode_max_pixels: int | None = None,
) -> BannerProcessed:
    """A page banner: RGB WebP (transparency flattened on white), an optional smaller copy, the
    source size and a 3 x 3 brightness grid for the readability warning.

    `full_decode_max_pixels` is a lower cap for PNG / WebP / GIF, which are decoded in full; a JPEG
    shrinks while it decodes (draft), so a big phone photo keeps the general `max_pixels` cap."""
    try:
        img = _open(file, max_pixels)
    except (MemoryError, struct.error) as exc:
        raise ImageRejected(gettext_noop("The file is not a readable image.")) from exc
    full_decode = img.format not in ("JPEG", "MPO")  # header only so far
    if full_decode and full_decode_max_pixels and img.width * img.height > full_decode_max_pixels:
        raise ImageRejected(gettext_noop("The image has too many pixels."))
    try:
        img.seek(0)  # MPO: the first picture only
        width, height = img.size  # before draft() shrinks the decode
        if img.getexif().get(0x0112) in (5, 6, 7, 8):  # Orientation: a quarter turn
            width, height = height, width
        if img.format in ("JPEG", "MPO"):
            img.draft(img.mode, _DRAFT_SIZE)
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or "transparency" in img.info:
            rgba = img.convert("RGBA")
            img = Image.new("RGB", rgba.size, (255, 255, 255))
            img.paste(rgba, mask=rgba.getchannel("A"))
        else:
            img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)  # only ever shrinks
        small = None
        if small_side is not None:
            copy = img.copy()
            copy.thumbnail((small_side, small_side), Image.Resampling.LANCZOS)
            small = _encode(copy)
        luma = list(img.convert("L").resize((3, 3), Image.Resampling.BOX).tobytes())
        main = _encode(img)
    except (
        OSError,
        SyntaxError,
        ValueError,
        MemoryError,
        struct.error,
        Image.DecompressionBombError,
    ) as exc:
        raise ImageRejected(gettext_noop("The file is not a readable image.")) from exc
    return BannerProcessed(main=main, small=small, width=width, height=height, luma=luma)
