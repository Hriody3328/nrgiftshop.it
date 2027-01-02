"""HTTP side of the reports (plan-025): the frameable document, the PDF and Excel downloads and
the viewer's context. Reports hold customer data: never cached."""

import copy
import logging
import re
import secrets
import time
from collections.abc import Callable, Mapping
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.utils.csp import CSP
from django.utils.http import content_disposition_header
from django.utils.translation import gettext

from apps.core.xlsx_export import XLSX_MIME
from integrations.pdf import PdfError, PdfUnavailable, get_pdf_renderer

logger = logging.getLogger(__name__)

MAX_FILENAME = 100
# One PDF at a time across the workers (the cache is in the database): WeasyPrint is CPU heavy and
# there are only a few sync workers. The lock's value is the holder's token, so only the holder
# releases it; its expiry (gunicorn's 30 s timeout and a margin) frees it if a worker is killed
# mid-render. A caller waits a few seconds for it before it is told the engine is busy.
PDF_LOCK_KEY = "pdf-render"
PDF_LOCK_SECONDS = 35
PDF_LOCK_WAIT_SECONDS = 4.0
_LOCK_POLL_SECONDS = 0.25
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def no_store(response: HttpResponse) -> HttpResponse:
    patch_cache_control(response, no_store=True, private=True)
    return response


def safe_filename(*parts: object, ext: str) -> str:
    """`part-part.ext` with only `[A-Za-z0-9._-]`, at most 100 characters."""
    suffix = "." + (_UNSAFE.sub("", ext).strip(".") or "bin")
    stem = _UNSAFE.sub("-", "-".join(str(part) for part in parts)).strip("-.")
    stem = stem[: MAX_FILENAME - len(suffix)].rstrip("-.")
    return (stem or "report") + suffix


def xlsx_response(data: bytes, *, filename: str) -> HttpResponse:
    response = HttpResponse(data, content_type=XLSX_MIME)
    response["Content-Disposition"] = content_disposition_header(True, filename)
    response["X-Content-Type-Options"] = "nosniff"
    return no_store(response)


def render_doc_html(template: str, ctx: Mapping[str, Any]) -> str:
    """The standalone report document. Rendered without a request (no context processors), so the
    frame and the PDF get the same markup; the presenter passes everything, `shop_name` included."""
    return render_to_string(template, {**ctx, "demo_site": settings.DEMO_SITE})


def doc_csp() -> dict[str, Any]:
    """A copy of `SECURE_CSP` for the document only: our own pages may frame it, nothing in it may
    run, connect or submit."""
    policy: dict[str, Any] = copy.deepcopy(dict(settings.SECURE_CSP))
    policy["frame-ancestors"] = [CSP.SELF]
    for name in ("script-src", "connect-src", "form-action", "base-uri"):
        policy[name] = [CSP.NONE]
    # No allow-scripts: the document can never lift its own sandbox. allow-modals is for print().
    policy["sandbox"] = ["allow-same-origin", "allow-modals"]
    return policy


def doc_response(html: str) -> HttpResponse:
    response = HttpResponse(html)
    response._csp_config = doc_csp()  # type: ignore[attr-defined]
    response["X-Frame-Options"] = "SAMEORIGIN"
    response["X-Content-Type-Options"] = "nosniff"
    return no_store(response)


def _pdf_failed(
    request: HttpRequest, back_url: str, *, busy: bool = False, missing: bool = False
) -> HttpResponse:
    context = {"back_url": back_url, "busy": busy, "missing_tools": missing and settings.DEBUG}
    response = render(request, "portal/reports/pdf_failed.html", context, status=503)
    return no_store(response)


def _take_pdf_lock() -> str | None:
    """The lock's token, or None when another render still holds it after the wait."""
    token = secrets.token_hex(8)
    deadline = time.monotonic() + PDF_LOCK_WAIT_SECONDS
    while not cache.add(PDF_LOCK_KEY, token, PDF_LOCK_SECONDS):
        if time.monotonic() >= deadline:
            return None
        time.sleep(_LOCK_POLL_SECONDS)
    return token


def _release_pdf_lock(token: str) -> None:
    if cache.get(PDF_LOCK_KEY) == token:  # never another holder's lock (ours may have expired)
        cache.delete(PDF_LOCK_KEY)


def pdf_response(
    request: HttpRequest, build: Callable[[], str], *, filename: str, back_url: str
) -> HttpResponse:
    """The document `build()` returns, as a PDF attachment, or the portal's 503 page when the
    engine is busy, missing or failing. The document is built under the lock, so a busy engine
    costs no queries. The log holds class names only: the document holds customer data."""
    token = _take_pdf_lock()
    if token is None:
        return _pdf_failed(request, back_url, busy=True)
    try:
        data = get_pdf_renderer().render(build())
    except PdfError as exc:  # its message is the engine's exception class (integrations.pdf)
        logger.error("Report PDF failed: %s (%s)", type(exc).__name__, exc)
        return _pdf_failed(request, back_url, missing=isinstance(exc, PdfUnavailable))
    finally:
        _release_pdf_lock(token)
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(True, filename)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    return no_store(response)


def viewer_context(
    *,
    kind: str,
    doc_url: str,
    pdf_url: str,
    xlsx_url: str,
    back_url: str,
    ref: str = "",
    back_label: str = "",
) -> dict[str, Any]:
    """Context of `portal/reports/viewer.html`: `kind` is what the report is ("Packing slip"),
    `ref` which one (an order number, a month, a supplier)."""
    return {
        "report": {
            "kind": str(kind),
            "ref": str(ref),
            "title": f"{kind} {ref}".strip(),
            "doc_url": doc_url,
            "pdf_url": pdf_url,
            "xlsx_url": xlsx_url,
            "back_url": back_url,
            "back_label": str(back_label) or gettext("Back"),
        }
    }


def report_link(*, kind: str, ref: str, name: str, kwargs: Mapping[str, Any]) -> dict[str, str]:
    """One report for a link that opens it in the portal's modal (plan-025 change 1,
    `portal/reports/_modal_link.html`). `name` is the viewer's URL name: `url` is the viewer page
    (a new tab, no JS), `doc_url` the frame, `pdf_url` / `xlsx_url` the downloads."""
    kw = dict(kwargs)
    return {
        "kind": str(kind),
        "ref": str(ref),
        "url": reverse(f"portal:{name}", kwargs=kw),
        "doc_url": reverse(f"portal:{name}_doc", kwargs=kw),
        "pdf_url": reverse(f"portal:{name}_pdf", kwargs=kw),
        "xlsx_url": reverse(f"portal:{name}_xlsx", kwargs=kw),
    }
