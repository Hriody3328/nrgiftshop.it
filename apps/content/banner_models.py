"""Home page banners (plan-009 slice A): one hero and two promo slots.

Data and DB constraints only; the rules live in `banner_rules.py`, writes in
`services/banners.py`, reads in `selectors.py`. `updated_at` is a stamp the services set
explicitly (no `auto_now`): the stale-edit guard compares it.
"""

import uuid
from typing import Any

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Slot(models.TextChoices):
    HERO = "hero", "Hero"
    PROMO_A = "promo_a", "Promo left"
    PROMO_B = "promo_b", "Promo right"


class BannerStatus(models.TextChoices):
    """The stored state; live / scheduled / waiting / ended are derived (`banner_rules`)."""

    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"


class LinkKind(models.TextChoices):
    SHOP = "shop", "Shop"
    NEW = "new", "New arrivals"
    OFFERS = "offers", "Offers"
    CATEGORY = "category", "Category"
    OCCASION = "occasion", "Occasion"
    RECIPIENT = "recipient", "Recipient"
    ABOUT = "about", "About us"
    CONTACT = "contact", "Contact"
    PATH = "path", "Page on this site"


class Position(models.TextChoices):
    LEFT = "left", "Left"
    CENTER = "center", "Centre"
    RIGHT = "right", "Right"


class Tone(models.TextChoices):
    LIGHT = "light", "Light text"
    DARK = "dark", "Dark text"


class Focus(models.TextChoices):
    TOP_LEFT = "tl", "Top left"
    TOP_CENTER = "tc", "Top"
    TOP_RIGHT = "tr", "Top right"
    MIDDLE_LEFT = "ml", "Left"
    MIDDLE_CENTER = "mc", "Centre"
    MIDDLE_RIGHT = "mr", "Right"
    BOTTOM_LEFT = "bl", "Bottom left"
    BOTTOM_CENTER = "bc", "Bottom"
    BOTTOM_RIGHT = "br", "Bottom right"


def banner_image_path(instance: "Banner", filename: str) -> str:
    """A random name: the upload name is dropped and a URL is never reused."""
    return f"banners/{uuid.uuid4().hex}.webp"


def _image_field() -> "models.ImageField[Any, Any]":
    return models.ImageField(upload_to=banner_image_path, max_length=200, null=True, blank=True)


class Banner(models.Model):
    slot = models.CharField(max_length=8, choices=Slot.choices)
    name = models.CharField(max_length=80)  # portal only
    status = models.CharField(
        max_length=9, choices=BannerStatus.choices, default=BannerStatus.DRAFT
    )
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)  # first publish

    eyebrow_it = models.CharField(max_length=40, blank=True)  # hero only
    eyebrow_en = models.CharField(max_length=40, blank=True)  # hero only
    headline_it = models.CharField(max_length=70, blank=True)
    headline_en = models.CharField(max_length=70, blank=True)
    accent_it = models.CharField(max_length=50, blank=True)  # hero only
    accent_en = models.CharField(max_length=50, blank=True)  # hero only
    text_it = models.CharField(max_length=180, blank=True)
    text_en = models.CharField(max_length=180, blank=True)
    cta_text_it = models.CharField(max_length=28, blank=True)
    cta_text_en = models.CharField(max_length=28, blank=True)
    cta_kind = models.CharField(max_length=10, choices=LinkKind.choices, blank=True)
    cta_ref = models.CharField(max_length=200, blank=True)
    cta2_text_it = models.CharField(max_length=28, blank=True)  # hero only
    cta2_text_en = models.CharField(max_length=28, blank=True)  # hero only
    cta2_kind = models.CharField(max_length=10, choices=LinkKind.choices, blank=True)  # hero only
    cta2_ref = models.CharField(max_length=200, blank=True)  # hero only

    position = models.CharField(max_length=6, choices=Position.choices, default=Position.LEFT)
    tone = models.CharField(max_length=5, choices=Tone.choices, default=Tone.LIGHT)
    focus = models.CharField(max_length=2, choices=Focus.choices, default=Focus.MIDDLE_CENTER)

    image = _image_field()
    image_small = _image_field()
    image_mobile = _image_field()
    image_w = models.PositiveIntegerField(null=True, blank=True)  # source size
    image_h = models.PositiveIntegerField(null=True, blank=True)
    mobile_w = models.PositiveIntegerField(null=True, blank=True)
    mobile_h = models.PositiveIntegerField(null=True, blank=True)
    image_luma = models.JSONField(default=list, blank=True)  # 9 ints, set by the services
    mobile_luma = models.JSONField(default=list, blank=True)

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
        indexes = [
            models.Index(
                fields=["slot", "starts_at"],
                condition=Q(status="published"),
                name="content_banner_live",
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(slot__in=Slot.values), name="content_banner_slot_ok"
            ),
            models.CheckConstraint(
                condition=Q(status__in=BannerStatus.values), name="content_banner_status_ok"
            ),
            models.CheckConstraint(
                condition=Q(position__in=Position.values), name="content_banner_position_ok"
            ),
            models.CheckConstraint(
                condition=Q(tone__in=Tone.values), name="content_banner_tone_ok"
            ),
            models.CheckConstraint(
                condition=Q(focus__in=Focus.values), name="content_banner_focus_ok"
            ),
            models.CheckConstraint(
                condition=Q(cta_kind__in=["", *LinkKind.values]),
                name="content_banner_cta_kind_ok",
            ),
            models.CheckConstraint(
                condition=Q(cta2_kind__in=["", *LinkKind.values]),
                name="content_banner_cta2_kind_ok",
            ),
            models.CheckConstraint(
                condition=Q(ends_at__isnull=True)
                | Q(starts_at__isnull=True)
                | Q(ends_at__gt=F("starts_at")),
                name="content_banner_window_ok",
            ),
            models.CheckConstraint(
                condition=Q(status="draft") | Q(starts_at__isnull=False),
                name="content_banner_published_has_start",
            ),
            models.CheckConstraint(
                condition=Q(status="draft")
                | (
                    Q(image__isnull=False)
                    & ~Q(image="")
                    & ~Q(headline_it="")
                    & ~Q(cta_text_it="")
                    & ~Q(cta_kind="")
                ),
                name="content_banner_published_complete",
            ),
            models.CheckConstraint(
                condition=Q(status="draft") | Q(cta2_kind="") | ~Q(cta2_text_it=""),
                name="content_banner_cta2_complete",
            ),
            models.CheckConstraint(
                condition=Q(slot="hero")
                | Q(
                    eyebrow_it="",
                    eyebrow_en="",
                    accent_it="",
                    accent_en="",
                    cta2_kind="",
                    cta2_text_it="",
                    cta2_text_en="",
                ),
                name="content_banner_hero_only",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=r"\S"), name="content_banner_name_not_blank"
            ),
        ]

    def __str__(self) -> str:
        return f"Banner#{self.pk}"
