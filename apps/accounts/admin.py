import contextlib

from allauth.socialaccount.models import SocialApp, SocialToken
from django.contrib import admin
from django.contrib.admin.sites import NotRegistered
from django.http import HttpRequest

from .models import User

# Google keys come from settings; a second SocialApp row would break allauth's `get_app` (R26),
# and no token is ever stored. allauth.socialaccount is listed before this app, so its admin
# module has already registered these by now. SocialAccount stays (stale links, R8).
for _model in (SocialApp, SocialToken):
    with contextlib.suppress(NotRegistered):
        admin.site.unregister(_model)


@admin.register(User)
class UserAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only by default: daily user work happens in the portal."""

    list_display = (
        "id",
        "email",
        "username",
        "role",
        "language",
        "is_active",
        "is_staff",
        "date_joined",
    )
    list_filter = ("role", "is_active")
    search_fields = ("email", "username", "full_name")
    ordering = ("id",)
    exclude = ("password",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: User | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: User | None = None) -> bool:
        return False
