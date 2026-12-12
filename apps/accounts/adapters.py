from allauth.account.adapter import DefaultAccountAdapter
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest


class ClosedAccountAdapter(DefaultAccountAdapter):
    """Public signup is closed until plan-007; internal users are created by the owner."""

    def is_open_for_signup(self, request: HttpRequest) -> bool:
        return False

    def populate_username(self, request: HttpRequest, user) -> None:  # type: ignore[no-untyped-def]
        """Usernames are optional and set by the owner; never invent one from the email."""
        return None

    def set_password(self, user, password: str) -> None:  # type: ignore[no-untyped-def]
        """Write only the password, on a locked fresh row, and only if the account is still
        active and its stored hash is the one this request saw. A stale request user can then
        never overwrite what the owner changed (role, active flag) or revive a closed account."""
        from apps.accounts.models import User

        with transaction.atomic():
            row = (
                User.objects.select_for_update(no_key=True)
                .only("password", "is_active")
                .filter(pk=user.pk)
                .first()
            )
            if row is None or not row.is_active or row.password != user.password:
                raise PermissionDenied("The account changed; start again.")
            user.set_password(password)
            user.save(update_fields=["password"])
