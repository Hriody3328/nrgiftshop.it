"""System checks of the portal (registered in `PortalConfig.ready()`)."""

from typing import Any

from django.core.checks import Tags, Warning, register

from integrations.pdf import PdfUnavailable, get_pdf_renderer


@register(Tags.security, deploy=True)
def check_pdf_engine(app_configs: Any = None, **kwargs: Any) -> list[Warning]:
    """`check --deploy` only: a developer PC without Pango is fine (the downloads answer 503)."""
    try:
        renderer = get_pdf_renderer()
    except PdfUnavailable:
        return []  # the fake outside the tests: core.E001 reports it
    except ImportError:
        return [
            Warning(
                "PDF_RENDERER cannot be imported: report PDF downloads will fail.",
                hint="Check the dotted path in PDF_RENDERER.",
                id="portal.W001",
            )
        ]
    if getattr(renderer, "available", lambda: True)():
        return []
    return [
        Warning(
            "WeasyPrint cannot load: report PDF downloads will fail.",
            hint="Install the Pango libraries (docker/Dockerfile, docs/ops/pdf-windows.md).",
            id="portal.W001",
        )
    ]
