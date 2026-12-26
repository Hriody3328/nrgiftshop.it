"""Builders for the banner tests: real banners through the services, image files in memory."""

import io
from datetime import datetime, timedelta
from typing import Any

from django.utils import timezone
from PIL import Image

from apps.content.banner_models import Banner
from apps.content.services.banners import BannerInput, create_banner, publish_banner


def image_file(
    size: tuple[int, int] = (1920, 800),
    colour: Any = (20, 20, 20),
    fmt: str = "PNG",
    mode: str = "RGB",
) -> io.BytesIO:
    buf = io.BytesIO()
    Image.new(mode, size, colour).save(buf, format=fmt)
    buf.seek(0)
    return buf


def banner_input(slot: str = "hero", **over: Any) -> BannerInput:
    """A complete, publishable input with a fresh image of a fitting size."""
    values: dict[str, Any] = {
        "slot": slot,
        "name": "Christmas",
        "headline_it": "Buon Natale",
        "cta_text_it": "Scopri",
        "cta_kind": "shop",
    }
    if "image" not in over:
        values["image"] = image_file((1920, 800) if slot == "hero" else (1200, 760))
    values.update(over)
    return BannerInput(**values)


def make_banner(actor: Any, slot: str = "hero", **over: Any) -> Banner:
    return create_banner(actor=actor, data=banner_input(slot, **over))


def make_live(actor: Any, slot: str = "hero", **over: Any) -> Banner:
    banner = make_banner(actor, slot, **over)
    return publish_banner(banner.pk, actor=actor, loaded_at=banner.updated_at)


def row(
    slot: str = "hero",
    starts: float | None = -1,
    ends: float | None = None,
    status: str = "published",
    **over: Any,
) -> Banner:
    """A stored row without files on disk; `starts` / `ends` are hours from now."""
    now: datetime = over.pop("now", None) or timezone.now()
    values: dict[str, Any] = {
        "slot": slot,
        "name": "Row",
        "status": status,
        "starts_at": None if starts is None else now + timedelta(hours=starts),
        "ends_at": None if ends is None else now + timedelta(hours=ends),
        "image": "banners/x.webp",
        "headline_it": "Titolo",
        "cta_text_it": "Vai",
        "cta_kind": "shop",
    }
    values.update(over)
    return Banner.objects.create(**values)
