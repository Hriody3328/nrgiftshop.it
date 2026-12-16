"""`auth_layout`: which base template the allauth pages extend (plan-007 §2.3)."""

from django.http import HttpRequest

PORTAL_LAYOUT = "portal/base.html"
STOREFRONT_LAYOUT = "storefront/account/auth_base.html"
_STAFF_ANON_PREFIXES = ("/accounts/login/", "/accounts/2fa/")


def auth_layout(request: HttpRequest) -> dict[str, str]:
    """Staff, and anonymous visitors on the staff login or 2FA, keep the portal layout; every
    other visitor (customers, reset / cancel / error pages) gets the storefront one."""
    user = request.user
    if user.is_authenticated:
        staff = getattr(user, "role", None) in ("owner", "staff")
    else:
        staff = request.path.startswith(_STAFF_ANON_PREFIXES)
    return {"auth_layout": PORTAL_LAYOUT if staff else STOREFRONT_LAYOUT}
