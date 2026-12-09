"""Upload checks: images only, by content (magic bytes), no SVG, size limit."""

from typing import IO

from django.conf import settings
from django.core.exceptions import ValidationError

_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def sniff_image_type(head: bytes) -> str | None:
    for signature, content_type in _SIGNATURES:
        if head.startswith(signature):
            return content_type
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_image_upload(file: IO[bytes], *, max_bytes: int | None = None) -> str:
    """Return the detected content type, or raise ValidationError (SVG / other = refused)."""
    limit = max_bytes or settings.UPLOAD_MAX_BYTES
    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size == 0 or size > limit:
        raise ValidationError("File is empty or too large.", code="size")
    head = file.read(16)
    file.seek(0)
    content_type = sniff_image_type(head)
    if content_type is None:
        raise ValidationError("Only JPEG, PNG, GIF and WebP images are allowed.", code="type")
    return content_type
