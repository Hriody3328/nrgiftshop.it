"""Reads for the content app."""

from apps.accounts.models import Role, User


def active_owners() -> list[User]:
    """Active owners: they get the contact email when the shop email is blank."""
    return list(User.objects.filter(role=Role.OWNER, is_active=True).order_by("id"))
