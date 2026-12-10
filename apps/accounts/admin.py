from django.contrib import admin
from django.http import HttpRequest

from .models import User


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
