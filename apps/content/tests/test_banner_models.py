from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.content.models import Banner

from .banner_helpers import row

pytestmark = pytest.mark.django_db


def test_model_is_exported_and_drafts_are_lenient():
    b = Banner.objects.create(slot="promo_a", name="Empty draft")
    assert (b.status, b.position, b.tone, b.focus) == ("draft", "left", "light", "mc")
    assert str(b) == f"Banner#{b.pk}"


@pytest.mark.parametrize(
    ("over", "constraint"),
    [
        ({"slot": "other"}, "slot_ok"),
        ({"status": "live"}, "status_ok"),
        ({"position": "top"}, "position_ok"),
        ({"tone": "pink"}, "tone_ok"),
        ({"focus": "xx"}, "focus_ok"),
        ({"cta_kind": "blog"}, "cta_kind_ok"),
        ({"cta2_kind": "blog", "cta2_text_it": "x"}, "cta2_kind_ok"),
        ({"starts": -1, "ends": -2}, "window_ok"),
        ({"starts": None}, "published_has_start"),
        ({"image": None}, "published_complete"),
        ({"image": ""}, "published_complete"),
        ({"headline_it": ""}, "published_complete"),
        ({"cta_text_it": ""}, "published_complete"),
        ({"cta_kind": ""}, "published_complete"),
        ({"cta2_kind": "shop"}, "cta2_complete"),
        ({"slot": "promo_a", "eyebrow_it": "x"}, "hero_only"),
        ({"slot": "promo_b", "accent_en": "x"}, "hero_only"),
        ({"slot": "promo_b", "cta2_kind": "shop", "cta2_text_it": "x"}, "hero_only"),
        ({"name": "  "}, "name_not_blank"),
    ],
)
def test_check_constraints(over, constraint):
    with pytest.raises(IntegrityError, match=f"content_banner_{constraint}"), transaction.atomic():
        row(**over)


def test_end_equal_to_start_is_refused():
    now = timezone.now()
    with pytest.raises(IntegrityError), transaction.atomic():
        Banner.objects.create(slot="hero", name="x", starts_at=now, ends_at=now)
    Banner.objects.create(slot="hero", name="x", starts_at=now, ends_at=now + timedelta(seconds=1))
