"""Public-site content tables. plan-003 starts with the contact inbox; plan-009 adds pages."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length
from django.db.models.lookups import GreaterThanOrEqual, LessThanOrEqual


class ContactMessage(models.Model):
    """One message from the contact form. Holds personal data: purged after the retention window."""

    name = models.CharField(max_length=100)
    email = models.EmailField(max_length=254)
    phone = models.CharField(max_length=20, blank=True)
    message = models.TextField()
    language = models.CharField(max_length=2)
    privacy_version = models.CharField(max_length=40)
    ip_key = models.CharField(max_length=64, blank=True)  # salted hash, never the raw IP
    created_at = models.DateTimeField(auto_now_add=True)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    handled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["created_at"], name="content_cm_created")]
        constraints = [
            models.CheckConstraint(
                condition=Q(name__regex=r"\S"), name="content_contact_name_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(
                    GreaterThanOrEqual(Length("message"), 10),
                    LessThanOrEqual(Length("message"), 2000),
                ),
                name="content_contact_message_len",
            ),
            models.CheckConstraint(
                condition=Q(language__in=["it", "en"]), name="content_contact_language_valid"
            ),
        ]

    def __str__(self) -> str:
        return f"ContactMessage#{self.pk}"


# The banner and page tables live in their own modules; re-exported so Django finds them under
# `content`.
from .banner_models import Banner  # noqa: E402
from .page_models import Page, PageImage, PageVersion  # noqa: E402

__all__ = ["Banner", "ContactMessage", "Page", "PageImage", "PageVersion"]
