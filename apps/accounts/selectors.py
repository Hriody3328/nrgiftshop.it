import hashlib
from datetime import timedelta

from django.db.models import Case, IntegerField, QuerySet, Value, When
from django.utils import timezone

from apps.audit.models import ActivityLog

from .models import CustomerProfile, Role, User

RESET_LINK_INTERVAL_SECONDS = 60


def get_user_by_email(email: str) -> User | None:
    return User.objects.filter(email__iexact=email.strip()).first()


def active_owner_exists() -> bool:
    return User.objects.filter(role=Role.OWNER, is_active=True).exists()


def active_owner_count() -> int:
    return User.objects.filter(role=Role.OWNER, is_active=True).count()


def list_portal_users() -> QuerySet[User]:
    return User.objects.filter(role__in=[Role.OWNER, Role.STAFF]).order_by("date_joined")


def team_list() -> QuerySet[User]:
    """Owners and staff (never customers): active first, owners first, then name, then email."""
    return (
        User.objects.filter(role__in=[Role.OWNER, Role.STAFF])
        .annotate(
            role_rank=Case(
                When(role=Role.OWNER, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .order_by("-is_active", "role_rank", "full_name", "email")
    )


def team_member(user_id: int) -> User | None:
    """One owner or staff user; customers and unknown ids give None."""
    return User.objects.filter(pk=user_id, role__in=[Role.OWNER, Role.STAFF]).first()


def user_edit_token(user: User) -> str:
    """Fingerprint of the editable profile fields, to detect a parallel edit (no updated_at)."""
    raw = "\x1f".join([user.full_name, user.username or "", user.email, user.language, user.role])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def reset_link_sent_recently(user_id: int) -> bool:
    """A link was requested in the last 60 seconds and its mail did not fail afterwards
    (a failed send never blocks the retry)."""
    since = timezone.now() - timedelta(seconds=RESET_LINK_INTERVAL_SECONDS)
    base = ActivityLog.objects.filter(object_type="accounts.user", object_id=str(user_id))
    latest = (
        base.filter(action="user.password_reset_requested", at__gte=since).order_by("-id").first()
    )
    if latest is None:
        return False
    return not base.filter(action="user.password_reset_failed", id__gt=latest.id).exists()


def user_history(user_id: int, limit: int = 10) -> list[ActivityLog]:
    """The latest changes made to this user (newest first)."""
    return list(
        ActivityLog.objects.filter(object_type="accounts.user", object_id=str(user_id))
        .select_related("actor")
        .order_by("-at", "-id")[:limit]
    )


class CustomerLevel:
    GUEST = "guest"
    REGISTERED = "registered"
    VERIFIED = "verified"


def customer_level(user: User | None) -> str:
    """guest / registered / verified. Anyone who is not a customer account is a guest here
    (staff and owners buy as guests, V30). Registered = a name and a mobile on the profile
    (plan-007 adds "at least one address")."""
    if user is None or not user.is_authenticated or not user.is_active:
        return CustomerLevel.GUEST
    if user.role != Role.CUSTOMER:
        return CustomerLevel.GUEST
    profile = CustomerProfile.objects.filter(user_id=user.pk).first()
    if profile is None or not user.full_name.strip() or not profile.phone.strip():
        return CustomerLevel.GUEST
    return CustomerLevel.VERIFIED if profile.verified else CustomerLevel.REGISTERED
