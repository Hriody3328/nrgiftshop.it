from typing import TYPE_CHECKING, Any

from django.contrib.auth.base_user import BaseUserManager

if TYPE_CHECKING:
    from .models import User


class UserManager(BaseUserManager["User"]):
    """Email-only manager: lower-cases the address, no username."""

    use_in_migrations = True

    def create_user(self, email: str, password: str | None = None, **extra: Any) -> "User":
        if not email:
            raise ValueError("Email is required.")
        user = self.model(email=self.normalize_email(email).strip().lower(), **extra)
        user.set_password(password)  # None -> unusable password
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra: Any) -> "User":
        """`createsuperuser` creates the shop owner (same rules as `create_owner`)."""
        from . import services  # lazy: services imports the model

        extra.pop("is_staff", None)
        extra.pop("is_superuser", None)
        extra.pop("role", None)
        return services.create_owner(
            email,
            password,
            full_name=extra.pop("full_name", ""),
            language=extra.pop("language", "it"),
            force=True,
        )

    def get_by_natural_key(self, email: str | None) -> "User":
        return self.get(email__iexact=(email or "").strip())
