from django.contrib.auth.tokens import PasswordResetTokenGenerator


class ResetTokenGenerator(PasswordResetTokenGenerator):
    """Reset / invite link token bound to what the account IS, not to allauth's EmailAddress rows.

    Django's hash covers pk, password, last_login and the user's own email field, so any
    change of one of them kills the link. allauth's default generator also calls
    `sync_user_email_address` (writes rows while hashing) and mixes in stray EmailAddress
    addresses; this one does neither."""

    def _make_hash_value(self, user, timestamp):  # type: ignore[no-untyped-def]
        return super()._make_hash_value(user, timestamp)
