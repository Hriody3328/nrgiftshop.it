"""Content pages (plan-009 slice B): the draft on `Page`, immutable rows in `PageVersion`.

Data and DB constraints only; the rules live in `page_rules.py`, writes in `services/pages.py`,
reads in `page_selectors.py`. Triggers (migration 0003) freeze versions and keep the system
pages. `updated_at` is a stamp the services set explicitly: the stale-edit guard compares it.
"""

import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F, Func, Q, Value
from django.db.models.functions import Length
from django.db.models.lookups import Exact, LessThanOrEqual
from django.utils import timezone

BODY_MAX = 100_000
SLUG_REGEX = r"^[a-z0-9]+(-[a-z0-9]+)*$"


class PageKind(models.TextChoices):
    SYSTEM = "system", "Shop page"
    CUSTOM = "custom", "Your page"


class SystemKey(models.TextChoices):
    """The order of the portal list."""

    PRIVACY = "privacy", "Privacy policy"
    COOKIE = "cookie", "Cookie policy"
    TERMS = "terms", "Terms of sale"
    RETURNS = "returns", "Returns & refunds"
    SHIPPING = "shipping", "Shipping"
    FAQ = "faq", "FAQ"
    ABOUT = "about", "About us"
    CORPORATE = "corporate", "Corporate gifts"


def page_image_path(instance: "PageImage", filename: str) -> str:
    """A random name: the upload name is dropped and a URL is never reused."""
    return f"pages/{uuid.uuid4().hex}.webp"


def _faq_is_array(name: str) -> models.CheckConstraint:
    return models.CheckConstraint(
        condition=Exact(
            Func(F("faq"), function="jsonb_typeof", output_field=models.CharField()),
            Value("array"),
        ),
        name=name,
    )


def _body_len(name: str) -> models.CheckConstraint:
    return models.CheckConstraint(
        condition=Q(
            LessThanOrEqual(Length("body_it"), BODY_MAX),
            LessThanOrEqual(Length("body_en"), BODY_MAX),
        ),
        name=name,
    )


class PageImage(models.Model):
    file = models.ImageField(upload_to=page_image_path, max_length=200)
    width = models.PositiveIntegerField()  # stored size
    height = models.PositiveIntegerField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["created_at"], name="content_pimg_created")]

    def __str__(self) -> str:
        return f"PageImage#{self.pk}"


class Page(models.Model):
    """A page and its draft. `faq` = list of {q_it, q_en, a_it, a_en} (the FAQ page only)."""

    kind = models.CharField(max_length=6, choices=PageKind.choices)
    key = models.CharField(max_length=10, choices=SystemKey.choices, blank=True)  # "" = custom
    slug = models.CharField(max_length=60, blank=True)  # "" = system
    in_footer = models.BooleanField(default=False)

    title_it = models.CharField(max_length=120, blank=True)
    title_en = models.CharField(max_length=120, blank=True)
    meta_it = models.CharField(max_length=160, blank=True)
    meta_en = models.CharField(max_length=160, blank=True)
    body_it = models.TextField(blank=True)
    body_en = models.TextField(blank=True)
    faq = models.JSONField(default=list, blank=True)
    lead_image = models.ForeignKey(
        PageImage, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    draft_image_ids = ArrayField(models.BigIntegerField(), default=list, blank=True)

    draft_digest = models.CharField(max_length=64, blank=True)  # "" = empty draft
    published_digest = models.CharField(max_length=64, blank=True)  # "" = never
    first_published_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)  # the stamp; set by services

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=PageKind.values), name="content_page_kind_ok"
            ),
            models.CheckConstraint(
                condition=Q(kind="system", key__in=SystemKey.values, slug="", in_footer=False)
                | Q(kind="custom", key="", slug__regex=SLUG_REGEX),
                name="content_page_shape",
            ),
            _faq_is_array("content_page_faq_array"),
            models.CheckConstraint(
                condition=Q(key="faq") | Q(faq=[]), name="content_page_faq_only_faq"
            ),
            models.CheckConstraint(
                condition=Q(key="about") | Q(lead_image__isnull=True),
                name="content_page_lead_only_about",
            ),
            _body_len("content_page_body_len"),
            models.UniqueConstraint(
                fields=["key"], condition=Q(kind="system"), name="content_page_system_key"
            ),
            models.UniqueConstraint(
                fields=["slug"], condition=Q(kind="custom"), name="content_page_custom_slug"
            ),
        ]

    def __str__(self) -> str:
        return f"Page#{self.pk}"


class PageVersion(models.Model):
    """One publish: frozen in the DB except `withdrawn_at` (NULL -> a value, once)."""

    page = models.ForeignKey(Page, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveIntegerField()
    code = models.CharField(max_length=20, unique=True)

    title_it = models.CharField(max_length=120)
    title_en = models.CharField(max_length=120, blank=True)
    meta_it = models.CharField(max_length=160, blank=True)
    meta_en = models.CharField(max_length=160, blank=True)
    body_it = models.TextField(blank=True)
    body_en = models.TextField(blank=True)
    faq = models.JSONField(default=list, blank=True)
    lead_image = models.ForeignKey(
        PageImage, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    image_ids = ArrayField(models.BigIntegerField(), default=list, blank=True)

    digest = models.CharField(max_length=64)
    effective_from = models.DateTimeField()
    published_at = models.DateTimeField(default=timezone.now)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["page", "-effective_from", "-number"],
                condition=Q(withdrawn_at__isnull=True),
                name="content_pv_live",
            )
        ]
        constraints = [
            models.UniqueConstraint(fields=["page", "number"], name="content_pv_number"),
            models.CheckConstraint(condition=Q(number__gte=1), name="content_pv_number_ok"),
            models.CheckConstraint(
                condition=Q(title_it__regex=r"\S"), name="content_pv_title_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(withdrawn_at__isnull=True) | Q(withdrawn_at__lt=F("effective_from")),
                name="content_pv_withdrawn_before_live",
            ),
            _faq_is_array("content_pv_faq_array"),
            _body_len("content_pv_body_len"),
        ]

    def __str__(self) -> str:
        return f"PageVersion#{self.pk}"
