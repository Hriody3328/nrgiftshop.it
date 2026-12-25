"""The only files a PDF render may read: our own static files, from an allowlist (plan-025 AC8).

No network, no `file:`, no `data:`, no media. A URL is either a static file or refused."""

import os
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.exceptions import SuspiciousFileOperation

from .protocol import BASE_URL

MAX_ASSET_BYTES = 5 * 1024 * 1024
MIME_TYPES = {
    ".css": "text/css",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
_SAFE_PATH = re.compile(r"[A-Za-z0-9._/-]+")
_HOST = urlsplit(BASE_URL).netloc


@dataclass(frozen=True)
class Asset:
    data: bytes
    mime: str


class AssetRefused(Exception):
    """The URL is not an allowed static file. The message never repeats the URL."""


def _static_path(url: str) -> str:
    """The path below STATIC_URL that `url` names (query and fragment dropped)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise AssetRefused("malformed URL") from None
    # The exact netloc: no port, no user name, no other host.
    if parts.scheme != "https" or parts.netloc.lower() != _HOST:
        raise AssetRefused("not a static URL")
    path = unquote(parts.path)
    if not path.startswith(settings.STATIC_URL):
        raise AssetRefused("not under STATIC_URL")
    relative = path.removeprefix(settings.STATIC_URL)
    # Checked after unquoting; a second level of encoding leaves a `%`, which is refused.
    if not _SAFE_PATH.fullmatch(relative):
        raise AssetRefused("unsafe characters")
    if any(segment in ("", ".", "..") for segment in relative.split("/")):
        raise AssetRefused("unsafe path")
    return relative


def resolve(url: str) -> Asset:
    """The static file behind `url`, or `AssetRefused`."""
    relative = _static_path(url)
    mime = MIME_TYPES.get(PurePosixPath(relative).suffix.lower())
    if mime is None:
        raise AssetRefused("file type not allowed")
    try:
        found = finders.find(relative)
        if not isinstance(found, str) or not os.path.isfile(found):
            raise AssetRefused("no such static file")
        with open(found, "rb") as handle:
            data = handle.read(MAX_ASSET_BYTES + 1)
    except (SuspiciousFileOperation, OSError):
        raise AssetRefused("file not readable") from None
    if len(data) > MAX_ASSET_BYTES:
        raise AssetRefused("file too large")
    return Asset(data, mime)
