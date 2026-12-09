from django.db.models import QuerySet

from .models import Role, User


def get_user_by_email(email: str) -> User | None:
    return User.objects.filter(email__iexact=email.strip()).first()


def active_owner_exists() -> bool:
    return User.objects.filter(role=Role.OWNER, is_active=True).exists()


def list_portal_users() -> QuerySet[User]:
    return User.objects.filter(role__in=[Role.OWNER, Role.STAFF]).order_by("date_joined")
