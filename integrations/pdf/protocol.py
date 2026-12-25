"""PDF adapter contract (plan-025): errors, the renderer Protocol and the document base URL."""

from typing import Protocol

# Relative URLs of a document resolve against this host, which can never be routed (RFC 2606):
# whatever escapes the URL fetcher still reaches no network.
BASE_URL = "https://report.invalid/"


class PdfError(Exception):
    """The PDF could not be made. The message is a class name only: documents hold PII."""


class PdfUnavailable(PdfError):
    """The engine or its native libraries are missing."""


class PdfRenderer(Protocol):
    def render(self, html: str) -> bytes:
        """A PDF of a standalone HTML document; raises `PdfError`."""
        ...
