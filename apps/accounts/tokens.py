from allauth.core import context
from django.contrib.auth.tokens import PasswordResetTokenGenerator

from apps.core.hosts import face


class ResetTokenGenerator(PasswordResetTokenGenerator):
    """Reset / invite link token bound to what the account IS, not to allauth's EmailAddress rows.

    Django's hash covers pk, password, last_login and the user's own email field, so any
    change of one of them kills the link. allauth's default generator also calls
    `sync_user_email_address` (writes rows while hashing) and mixes in stray EmailAddress
    addresses; this one does neither."""

    def check_token(self, user, token):  # type: ignore[no-untyped-def]
        """A link opened on the other site (a staff link on the shop, a customer link on the
        portal) is an invalid link there: it could only end at a login that refuses (plan-028)."""
        from .host_rules import kind_allowed  # late: models are not ready when settings load this

        request = context.request
        if user is not None and request is not None and not kind_allowed(user, face(request)):
            return False
        return super().check_token(user, token)

    def _make_hash_value(self, user, timestamp):  # type: ignore[no-untyped-def]
        return super()._make_hash_value(user, timestamp)
