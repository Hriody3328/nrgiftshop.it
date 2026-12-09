from django.conf import settings
from django.db import models


class PortalPreference(models.Model):
    """A per-user UI setting (e.g. table or site view). Keys live in `selectors.REGISTRY`."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="portal_preferences"
    )
    key = models.CharField(max_length=40)
    value = models.CharField(max_length=40)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="portal_pref_user_key_uniq"),
        ]

    def __str__(self) -> str:
        return f"{self.user_id}:{self.key}={self.value}"
