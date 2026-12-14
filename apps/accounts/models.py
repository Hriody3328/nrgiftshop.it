from django.contrib.auth.base_user import AbstractBaseUser
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .managers import UserManager


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    STAFF = "staff", "Staff"
    CUSTOMER = "customer", "Customer"


class Language(models.TextChoices):
    IT = "it", "Italiano"
    EN = "en", "English"


USERNAME_RE = r"^[A-Za-z0-9][A-Za-z0-9._-]{2,29}$"
username_validator = RegexValidator(
    USERNAME_RE,
    _("3-30 letters, digits, dots, dashes or underscores; it starts with a letter or digit."),
)


class User(AbstractBaseUser):
    """Custom user, role-based. Sign in with the email or, if set, the username (letter case is
    ignored for both). `is_staff` (Django admin) is owner-only."""

    email = models.EmailField(max_length=254)
    # Optional login name: no "@", so it never looks like an email; unique ignoring letter case.
    # NULL (not "") when unset, so any number of users can have no username.
    username = models.CharField(  # noqa: DJ001
        max_length=30, null=True, blank=True, validators=[username_validator]
    )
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
            models.UniqueConstraint(Lower("username"), name="accounts_user_username_ci_unique"),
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


class VerifiedSource(models.TextChoices):
    DELIVERY = "delivery", "Delivery"
    OWNER = "owner", "Owner"


class CustomerProfile(models.Model):
    """Customer facts that money rules need (plan-005). plan-007 adds the rest (addresses...).

    `phone` is the customer's mobile; "Registered" needs a name and a mobile."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="customer_profile")
    phone = models.CharField(max_length=20, blank=True)
    verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_source = models.CharField(max_length=10, choices=VerifiedSource.choices, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(verified=False)
                | (models.Q(verified_at__isnull=False) & ~models.Q(verified_source="")),
                name="accounts_profile_verified_has_source",
            ),
        ]

    def __str__(self) -> str:
        return f"profile of user#{self.user_id}"
