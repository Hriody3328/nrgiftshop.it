"""WeasyPrint client. The library is imported only when used: it needs native Pango, which a
developer PC may not have (docs/ops/pdf-windows.md)."""

from typing import Any

from PIL import ImageFile

from . import assets
from .protocol import BASE_URL, PdfError, PdfUnavailable


def _load() -> tuple[Any, Any]:
    """The `weasyprint` package and its `urls` module; `PdfUnavailable` when they cannot load."""
    # Importing WeasyPrint switches on Pillow's truncated-image loading for the whole process,
    # which would make the upload check (apps.core.imaging) accept broken files: put it back.
    truncated = ImageFile.LOAD_TRUNCATED_IMAGES
    try:
        import weasyprint
        from weasyprint import urls
    except (ImportError, OSError) as exc:  # OSError: a native library is missing
        raise PdfUnavailable(type(exc).__name__) from None
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = truncated
    return weasyprint, urls


def _fetcher(urls: Any) -> Any:
    """WeasyPrint 70 takes a `URLFetcher` instance. `fetch` is replaced completely, so the
    library's own HTTP, file and data handlers are never reached."""

    class StaticFetcher(urls.URLFetcher):
        def fetch(self, url: str, headers: Any = None) -> Any:
            asset = assets.resolve(url)
            return urls.URLFetcherResponse(url, asset.data, {"Content-Type": asset.mime})

    return StaticFetcher(allowed_protocols=("https",), allow_redirects=False)


class WeasyPdfRenderer:
    def available(self) -> bool:
        try:
            _load()
        except PdfUnavailable:
            return False
        return True

    def render(self, html: str) -> bytes:
        weasyprint, urls = _load()
        try:
            document = weasyprint.HTML(string=html, base_url=BASE_URL, url_fetcher=_fetcher(urls))
            return bytes(document.write_pdf())
        except Exception as exc:  # no engine traceback: its frames hold the document
            raise PdfError(type(exc).__name__) from None
