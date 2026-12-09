"""Re-encode uploaded images: content check, pixel limit, EXIF stripped, WebP output.

Re-encoding drops EXIF (including GPS) and neutralises polyglot files. The pixel limit is
checked from the header BEFORE the image is decoded (Pillow's own limit is ~89 MP).
"""

import io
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
