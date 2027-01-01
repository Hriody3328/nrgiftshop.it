"""Which of the two sites a request is for (plan-028, D0016).

One project serves two addresses: the shop (`SITE_URL`) and the staff portal (`PORTAL_URL`).
`PORTAL_URL` empty = "single mode": both on one address (tests, the preview on a bare IP)."""

from enum import StrEnum
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.http import HttpRequest


class Face(StrEnum):
    SINGLE = "single"  # no split: one address serves both
    SHOP = "shop"
    PORTAL = "portal"
    NONE = "none"  # an allowed host that is neither site


def split_enabled() -> bool:
    return bool(settings.PORTAL_URL)


def _name(host: str) -> str:
    """The bare host name: lower case, no port, no trailing dot. Ports never tell the two sites
    apart, because browsers share cookies between the ports of one host."""
    return (urlsplit(f"//{host}").hostname or "").rstrip(".")


def face_of(host: str) -> Face:
    if not split_enabled():
        return Face.SINGLE
    name = _name(host)
    if name == _name(urlsplit(settings.PORTAL_URL).netloc):
        return Face.PORTAL
    if name == _name(urlsplit(settings.SITE_URL).netloc):
        return Face.SHOP
    # A developer's 127.0.0.1 or LAN address shows the shop; in production it is nothing.
    return Face.SHOP if settings.DEBUG else Face.NONE


def face(request: HttpRequest) -> Face:
    if not split_enabled():
        return Face.SINGLE
    try:
        return face_of(request.get_host())
    except DisallowedHost:
        return Face.NONE


def in_portal(request: HttpRequest) -> bool:
    """A portal page: the portal address, or `/portal/` while both share one address."""
    now = face(request)
    return now is Face.PORTAL or (now is Face.SINGLE and request.path.startswith("/portal/"))


def shop_url(path: str = "/") -> str:
    """Absolute address on the shop."""
    return settings.SITE_URL.rstrip("/") + path


def portal_url(path: str = "/portal/") -> str:
    """Absolute address on the portal (on the shared address in single mode)."""
    return (settings.PORTAL_URL or settings.SITE_URL).rstrip("/") + path
