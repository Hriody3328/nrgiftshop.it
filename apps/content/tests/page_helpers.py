"""Builders for the content page tests."""

from datetime import timedelta
from typing import Any

from django.utils import timezone

from apps.content.page_models import Page, PageImage, PageKind, PageVersion, SystemKey
from apps.content.services.pages import (
    PageInput,
    create_custom_page,
    publish_page,
    save_draft,
)

BODY = "<p>Testo italiano</p>"


def ensure_system_pages() -> None:
    """Put back the 8 seeded rows (a `transaction=True` test truncates them away)."""
    for key in SystemKey.values:
        Page.objects.get_or_create(kind=PageKind.SYSTEM, key=key)


def system_page(key: str) -> Page:
    ensure_system_pages()
    return Page.objects.get(kind=PageKind.SYSTEM, key=key)


def page_input(**over: Any) -> PageInput:
    values: dict[str, Any] = {"title_it": "Titolo", "body_it": BODY}
    values.update(over)
    return PageInput(**values)


def make_custom(actor: Any, slug: str = "news", **over: Any) -> Page:
    return create_custom_page(actor=actor, data=page_input(slug=slug, **over)).page


def publish(actor: Any, page: Page, effective_from: Any = None) -> PageVersion:
    page.refresh_from_db()
    version = publish_page(
        page.pk, actor=actor, loaded_at=page.updated_at, effective_from=effective_from
    )
    page.refresh_from_db()
    return version


def draft(actor: Any, page: Page, **over: Any) -> Page:
    page.refresh_from_db()
    return save_draft(page.pk, actor=actor, loaded_at=page.updated_at, data=page_input(**over)).page


def publish_system(actor: Any, key: str, effective_from: Any = None, **over: Any) -> PageVersion:
    return publish(actor, draft(actor, system_page(key), **over), effective_from)


def version_row(page: Page, number: int = 1, *, hours: float = -1, **over: Any) -> PageVersion:
    """A version inserted directly; `hours` = effective_from from now (the past is allowed)."""
    values: dict[str, Any] = {
        "page": page,
        "number": number,
        "code": f"{page.key or f'p{page.pk}'}-v{number}",
        "title_it": f"Titolo {number}",
        "body_it": BODY,
        "digest": f"d{number}",
        "effective_from": timezone.now() + timedelta(hours=hours),
    }
    values.update(over)
    return PageVersion.objects.create(**values)


def image_row(name: str = "a" * 32) -> PageImage:
    """An image row without a file on disk."""
    return PageImage.objects.create(file=f"pages/{name}.webp", width=800, height=600)
