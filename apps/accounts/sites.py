from typing import Any

from django.conf import settings
from django.contrib import admin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse


class OwnerAdminSite(admin.AdminSite):
    """Owner-only admin; login goes through allauth so rate limits and 2FA apply."""

    site_header = "NR Gift Shop admin"
    site_url = None  # no "View site": nothing of the portal leads to the shop (plan-028)

    def has_permission(self, request: HttpRequest) -> bool:
        user = request.user
        return bool(user.is_active and user.is_staff and getattr(user, "role", None) == "owner")

    def login(self, request: HttpRequest, extra_context: Any = None) -> HttpResponse:
        if request.user.is_authenticated:
            raise PermissionDenied  # logged in but not the owner: a redirect would loop
        return redirect_to_login(request.GET.get("next", request.path), settings.LOGIN_URL)
