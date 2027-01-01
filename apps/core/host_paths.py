"""Which addresses each site serves (plan-028, D0016). Pure rules; the middleware acts on them.

The portal is an allow-list: a new URL group is closed there until it is named here. The shop is
a deny-list of the staff-only groups, because it also answers its own 404 pages and language
redirects. `tests/hosts` requires every top-level URL group to be classified."""

from django.conf import settings

from .hosts import Face

HEALTH = ("/healthz", "/healthz/live")
STAFF_LOGIN = "/accounts/login/"
PORTAL_HOME = "/portal/"

_PORTAL_EXACT = (*HEALTH, "/favicon.ico")
_PORTAL_PREFIXES = (
    PORTAL_HOME,
    STAFF_LOGIN,
    "/accounts/logout/",
    "/accounts/password/",
    "/accounts/reauthenticate/",
    "/accounts/inactive/",
    "/accounts/2fa/",
    "/static/",
    "/media/",
)
_STAFF_ONLY_PREFIXES = (PORTAL_HOME, "/accounts/2fa/")


def _admin() -> str:
    return "/" + settings.ADMIN_URL.strip("/") + "/"


def staff_only(path: str) -> bool:
    """Also without the last slash: `/portal` must not be answered with a redirect to `/portal/`."""
    return f"{path}/".startswith((*_STAFF_ONLY_PREFIXES, _admin()))


def served(face: Face, path: str) -> bool:
    """Does this site answer `path` at all? (`/` on the portal and the staff login address on the
    shop are redirects, see `moved`.)"""
    if face is Face.SINGLE:
        return True
    if face is Face.NONE:
        return path in HEALTH
    if face is Face.PORTAL:
        # (without the last slash too: Django then adds it, still on the portal)
        return path in _PORTAL_EXACT or f"{path}/".startswith((*_PORTAL_PREFIXES, _admin()))
    return not staff_only(path)


def moved(face: Face, method: str, path: str) -> str | None:
    """`portal-home` / `shop-login` when a page load of `path` belongs elsewhere on the SAME
    site, else None. Nothing ever redirects from one site to the other."""
    if method not in ("GET", "HEAD"):
        return None
    if face is Face.PORTAL and path in ("/", "/portal"):
        return "portal-home"
    if face is Face.SHOP and path == STAFF_LOGIN:
        return "shop-login"
    return None
