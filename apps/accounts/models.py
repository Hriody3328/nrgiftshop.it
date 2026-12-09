from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from .managers import UserManager


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    STAFF = "staff", "Staff"
    CUSTOMER = "customer", "Customer"


class Language(models.TextChoices):
    IT = "it", "Italiano"
    EN = "en", "English"


class User(AbstractBaseUser):
    """Custom user: email login, role-based. `is_staff` (Django admin) is owner-only."""

    email = models.EmailField(max_length=254)
    full_name = models.CharField(max_length=150, blank=True)
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.CUSTOMER)
    language = models.CharField(max_length=2, choices=Language.choices, default=Language.IT)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []  # type: ignore[misc]

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("email"), name="accounts_user_email_ci_unique"),
            models.CheckConstraint(
                condition=models.Q(is_staff=False) | models.Q(role="owner"),
                name="accounts_user_is_staff_only_owner",
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=["owner", "staff", "customer"]),
                name="accounts_user_role_valid",
            ),
        ]
        indexes = [models.Index(fields=["role", "is_active"])]

    def __str__(self) -> str:
        return f"user#{self.pk}"  # never the email: keeps logs free of PII

    @property
    def is_owner(self) -> bool:
        return self.role == Role.OWNER

    # The owner may do everything in the admin; nobody else gets admin permissions.
    def has_perm(self, perm: str, obj: object = None) -> bool:
        return self.is_active and self.is_owner

    def has_module_perms(self, app_label: str) -> bool:
        return self.is_active and self.is_owner
