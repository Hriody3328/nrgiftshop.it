from django.conf import settings
from django.utils.module_loading import import_string

from .fake import FakePdfRenderer
from .protocol import BASE_URL, PdfError, PdfRenderer, PdfUnavailable

__all__ = ["BASE_URL", "PdfError", "PdfRenderer", "PdfUnavailable", "get_pdf_renderer"]


def get_pdf_renderer() -> PdfRenderer:
    """Renderer chosen by settings.PDF_RENDERER; the fake only where PDF_FAKE_ALLOWED."""
    cls = import_string(settings.PDF_RENDERER)
    if issubclass(cls, FakePdfRenderer) and not settings.PDF_FAKE_ALLOWED:
        raise PdfUnavailable("FakeRendererNotAllowed")
    renderer: PdfRenderer = cls()
    return renderer
