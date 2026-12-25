"""HTTP helpers, document shell and viewer of the reports (plan-025)."""

# ruff: noqa: F401, F811

import copy
import re
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.db import connection
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from apps.core.xlsx_export import XLSX_MIME
from apps.portal.reports import http as report_http
from apps.portal.reports.http import (
    doc_response,
    pdf_response,
    render_doc_html,
    safe_filename,
    viewer_context,
    xlsx_response,
)
from config.urls import urlpatterns as base_urlpatterns
from integrations.pdf import PdfError, PdfUnavailable
from integrations.pdf.fake import FakePdfRenderer

from .catalogue_fixtures import owner, owner_client


@pytest.mark.parametrize(
    ("parts", "ext", "name"),
    [
        (("packing-slip", "NR-2026-000021"), "pdf", "packing-slip-NR-2026-000021.pdf"),
        (("supplier-ledger", 7, "20260101"), ".xlsx", "supplier-ledger-7-20260101.xlsx"),
        (('a"b\r\nc', "../d é"), "pdf", "a-b-c-..-d.pdf"),
        (("..",), "pdf", "report.pdf"),
    ],
)
def test_safe_filename(parts, ext, name):
    assert safe_filename(*parts, ext=ext) == name


def test_safe_filename_is_capped():
    name = safe_filename("x" * 300, ext="xlsx")
    assert len(name) == 100 and name.endswith(".xlsx")


def test_xlsx_response_headers():
    response = xlsx_response(b"data", filename="receipt-1.xlsx")
    assert response.content == b"data"
    assert response["Content-Type"] == XLSX_MIME
    assert response["Content-Disposition"] == 'attachment; filename="receipt-1.xlsx"'
    assert response["X-Content-Type-Options"] == "nosniff"
    assert {"no-store", "private"} <= set(response["Cache-Control"].split(", "))


# ---- the document, the PDF and the viewer (WP2). No report exists yet: the views below are
# stand-ins, served through the real middleware and portal templates.

SECRET = "Signora Segreta"
LOCK = "pdf-render"
BUILT: list = []  # the lock's value each time the stand-in document is built


def _doc_view(request):
    return doc_response(render_doc_html("portal/reports/doc_base.html", {"shop_name": SECRET}))


def _pdf_view(request):
    def build():
        BUILT.append(cache.get(LOCK))
        return render_doc_html("portal/reports/doc_base.html", {"shop_name": SECRET})

    return pdf_response(request, build, filename="slip-1.pdf", back_url="/portal/test-report/")


def _viewer_view(request):
    context = viewer_context(
        kind="Packing slip",
        ref="NR-1",
        doc_url="/portal/test-report/doc/",
        pdf_url="/portal/test-report.pdf",
        xlsx_url="/portal/test-report.xlsx",
        back_url="/portal/orders/",
    )
    return render(request, "portal/reports/viewer.html", context)


urlpatterns = [
    path("portal/test-report/", _viewer_view),
    path("portal/test-report/doc/", _doc_view),
    path("portal/test-report.pdf", _pdf_view),
    *base_urlpatterns,
]
with_views = pytest.mark.urls(__name__)


@pytest.fixture(autouse=True)
def fake_pdf():
    FakePdfRenderer.reset()
    BUILT.clear()
    yield FakePdfRenderer
    FakePdfRenderer.reset()


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(report_http, "PDF_LOCK_WAIT_SECONDS", 0)


def _directives(response):
    parts = (p.strip().split(" ", 1) for p in response["Content-Security-Policy"].split(";"))
    return {p[0]: p[1] if len(p) > 1 else "" for p in parts}


@pytest.mark.django_db
@with_views
def test_only_the_document_may_be_framed(owner_client, settings):
    before = copy.deepcopy(dict(settings.SECURE_CSP))
    response = owner_client.get("/portal/test-report/doc/")
    csp = _directives(response)
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    assert csp["frame-ancestors"] == "'self'"
    for name in ("script-src", "connect-src", "form-action", "base-uri"):
        assert csp[name] == "'none'"
    assert csp["sandbox"] == "allow-same-origin allow-modals"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert {"no-store", "private"} <= set(response["Cache-Control"].split(", "))
    assert dict(settings.SECURE_CSP) == before

    page = owner_client.get("/portal/test-report/")
    assert page["X-Frame-Options"] == "DENY"
    assert _directives(page)["frame-ancestors"] == "'none'"
    assert "sandbox" not in _directives(page)


@pytest.mark.django_db
@with_views
def test_document_is_standalone(owner_client):
    html = owner_client.get("/portal/test-report/doc/").content.decode()
    assert '<meta name="report-doc" content="1">' in html and '<html lang="' in html
    assert "report-doc.css" in html and "fonts.css" in html and "logo-120.webp" in html
    assert 'class="r-doc ' in html and SECRET in html
    assert "<script" not in html and "<style" not in html and " style=" not in html
    assert "portal.css" not in html


@pytest.mark.django_db
@with_views
def test_viewer_downloads_are_plain_loads_and_the_frame_is_sandboxed(owner_client):
    html = owner_client.get("/portal/test-report/").content.decode()
    for url in ("/portal/test-report.pdf", "/portal/test-report.xlsx"):
        anchors = re.findall(rf'<a\b[^>]*href="{re.escape(url)}"[^>]*>', html)
        assert len(anchors) == 1
        assert 'hx-boost="false"' in anchors[0]
        assert not re.search(r"\sdownload(\s|=|>)", anchors[0])
    (frame,) = re.findall(r"<iframe\b[^>]*>", html)
    assert 'sandbox="allow-same-origin allow-modals"' in frame
    assert 'src="/portal/test-report/doc/"' in frame and 'title="Packing slip NR-1"' in frame
    assert re.search(r"<button[^>]*data-print data-print-frame disabled>", html)
    assert 'class="btn btn-line p-back" href="/portal/orders/" aria-label="Back"' in html
    assert "reports.css" in html and "report-viewer.js" in html and "print.js" in html
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert "<style" not in html and ' style="' not in html and " onclick=" not in html


@pytest.mark.django_db
@with_views
def test_pdf_download_headers(owner_client, fake_pdf):
    response = owner_client.get("/portal/test-report.pdf")
    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == 'attachment; filename="slip-1.pdf"'
    assert response["Content-Security-Policy"] == "sandbox"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert {"no-store", "private"} <= set(response["Cache-Control"].split(", "))
    assert len(fake_pdf.rendered) == 1
    assert cache.get(LOCK) is None


@pytest.mark.django_db
@with_views
def test_one_pdf_at_a_time(owner_client, fake_pdf, no_wait):
    cache.add(LOCK, "other", 60)  # another worker is rendering
    response = owner_client.get("/portal/test-report.pdf")
    assert response.status_code == 503
    assert "Another PDF is being made" in response.content.decode()
    assert fake_pdf.rendered == [] and BUILT == []  # a busy engine costs no document either
    assert cache.get(LOCK) == "other"  # the busy caller does not release the other one's lock


@pytest.mark.django_db
@with_views
def test_a_busy_engine_is_waited_for(owner_client, fake_pdf, monkeypatch):
    cache.add(LOCK, "other", 60)
    waits = []

    def other_one_finishes(seconds):
        waits.append(seconds)
        cache.delete(LOCK)

    monkeypatch.setattr(
        report_http, "time", SimpleNamespace(monotonic=time.monotonic, sleep=other_one_finishes)
    )
    response = owner_client.get("/portal/test-report.pdf")
    assert response.status_code == 200 and len(fake_pdf.rendered) == 1
    assert len(waits) == 1 and cache.get(LOCK) is None


@pytest.mark.django_db
@with_views
def test_the_document_is_built_and_rendered_under_the_lock(owner_client, monkeypatch):
    seen = []
    monkeypatch.setattr(
        FakePdfRenderer, "render", lambda self, html: seen.append(cache.get(LOCK)) or b"%PDF"
    )
    owner_client.get("/portal/test-report.pdf")
    (token,) = seen
    assert isinstance(token, str) and len(token) == 16 and [token] == BUILT
    assert cache.get(LOCK) is None


@pytest.mark.django_db
@with_views
def test_only_the_holder_releases_the_lock(owner_client, monkeypatch):
    def expire_and_lose_the_lock(self, html):
        cache.set(LOCK, "next-worker", 60)  # ours expired and another worker took it
        return b"%PDF"

    monkeypatch.setattr(FakePdfRenderer, "render", expire_and_lose_the_lock)
    assert owner_client.get("/portal/test-report.pdf").status_code == 200
    assert cache.get(LOCK) == "next-worker"


@pytest.mark.django_db
@with_views
def test_an_expired_lock_is_taken_over(owner_client, fake_pdf, no_wait):
    """A worker killed mid-render leaves its lock behind: its expiry frees it."""
    assert report_http.PDF_LOCK_SECONDS < 60
    cache.add(LOCK, "killed-worker", report_http.PDF_LOCK_SECONDS)
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE django_cache SET expires = %s WHERE cache_key = %s",
            [timezone.now() - timedelta(seconds=1), cache.make_and_validate_key(LOCK)],
        )
    assert owner_client.get("/portal/test-report.pdf").status_code == 200
    assert len(fake_pdf.rendered) == 1 and cache.get(LOCK) is None


@pytest.mark.django_db
@with_views
@pytest.mark.parametrize("failure", [PdfError, PdfUnavailable])
def test_a_failing_engine_gives_the_portal_503_page(owner_client, fake_pdf, caplog, failure):
    fake_pdf.fail = failure
    response = owner_client.get("/portal/test-report.pdf")
    html = response.content.decode()
    assert response.status_code == 503
    assert "The PDF could not be made" in html and 'data-shell="portal"' in html
    assert 'href="/portal/test-report/"' in html and "pdf-windows.md" not in html
    assert "no-store" in response["Cache-Control"]
    assert f"Report PDF failed: {failure.__name__} (FakeFailure)" in caplog.text
    assert SECRET not in caplog.text and "<html" not in caplog.text
    assert cache.get(LOCK) is None  # released after an error

    fake_pdf.fail = None
    assert owner_client.get("/portal/test-report.pdf").status_code == 200


@pytest.mark.django_db
@with_views
def test_debug_names_the_setup_doc_when_the_tools_are_missing(owner_client, fake_pdf, settings):
    settings.DEBUG = True
    fake_pdf.fail = PdfUnavailable
    assert "docs/ops/pdf-windows.md" in owner_client.get("/portal/test-report.pdf").content.decode()
    fake_pdf.fail = PdfError
    assert "pdf-windows.md" not in owner_client.get("/portal/test-report.pdf").content.decode()
