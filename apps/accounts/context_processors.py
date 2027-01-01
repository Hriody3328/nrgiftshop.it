"""`auth_layout`: which base template the allauth pages extend (plan-007 §2.3)."""

from django.http import HttpRequest

from apps.core.hosts import Face, face

PORTAL_LAYOUT = "portal/base.html"
STOREFRONT_LAYOUT = "storefront/account/auth_base.html"
_STAFF_ANON_PREFIXES = ("/accounts/login/", "/accounts/2fa/")


def auth_layout(request: HttpRequest) -> dict[str, object]:
    """On a site of its own (plan-028) each side keeps its own layout. On one shared address:
    staff, and anonymous visitors on the staff login or 2FA, keep the portal layout; every other
    visitor (customers, reset / cancel / error pages) gets the storefront one."""
    here = face(request)
    user = request.user
    if here is not Face.SINGLE:
        staff = here is Face.PORTAL
    elif user.is_authenticated:
        staff = getattr(user, "role", None) in ("owner", "staff")
    else:
        staff = request.path.startswith(_STAFF_ANON_PREFIXES)
    return {"auth_layout": PORTAL_LAYOUT if staff else STOREFRONT_LAYOUT, "site_face": str(here)}
