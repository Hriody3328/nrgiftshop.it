"""System checks of the core app (registered in `CoreConfig.ready()`)."""

from typing import Any

from django.conf import settings
from django.core.checks import Error, Tags, register


@register(Tags.security)
def check_pdf_renderer(app_configs: Any = None, **kwargs: Any) -> list[Error]:
    if str(getattr(settings, "PDF_RENDERER", "")).endswith("FakePdfRenderer") and not getattr(
        settings, "PDF_FAKE_ALLOWED", False
    ):
        return [
            Error("PDF_RENDERER is the fake renderer outside the test settings.", id="core.E001")
        ]
    return []
