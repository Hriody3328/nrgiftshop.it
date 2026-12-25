"""PDF adapter (plan-025 WP1): the static-only fetcher, the clients and one real render."""

import builtins
import io
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.staticfiles import finders
from django.core.exceptions import SuspiciousFileOperation

from integrations.pdf import PdfError, PdfUnavailable, assets, get_pdf_renderer, weasy
from integrations.pdf.fake import FakePdfRenderer

ROOT = Path(__file__).resolve().parents[2]
BASE = "https://report.invalid/static/"
LOGO = "storefront/img/logo-120.webp"
FONT = "storefront/fonts/inter-latin-400-normal.woff2"


@pytest.fixture(autouse=True)
def clean_fake():
    FakePdfRenderer.reset()
    yield
    FakePdfRenderer.reset()


# --- the fetcher ------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "mime"),
    [
        (BASE + "storefront/css/fonts.css?v=0a1b2c", "text/css"),
        (BASE + FONT, "font/woff2"),
        (BASE + LOGO + "#x", "image/webp"),
        (BASE + "storefront/img/logo%2Ejpg", "image/jpeg"),
    ],
)
def test_static_files_are_served(url, mime):
    asset = assets.resolve(url)
    assert asset.mime == mime and asset.data


@pytest.mark.parametrize(
    "url",
    [
        "http://report.invalid/static/" + LOGO,
        "https://evil.example/static/" + LOGO,
        "https://report.invalid.evil.example/static/" + LOGO,
        "https://report.invalid@evil.example/static/" + LOGO,
        "https://user:pass@report.invalid/static/" + LOGO,
        "https://report.invalid:443/static/" + LOGO,
        "https://[report.invalid/static/" + LOGO,
        "https://report.invalid/media/public/photo.png",
        "https://report.invalid/" + LOGO,
        BASE + "../config/settings/base.py",
        BASE + "storefront/../storefront/img/logo.jpg",
        BASE + "%2e%2e/logo.png",
        BASE + "storefront%2F..%2F..%2Fsecret.png",
        BASE + "%252e%252e/logo.png",
        BASE + "storefront/./img/logo.jpg",
        BASE + "/etc/passwd.png",
        BASE + "C:/Windows/win.png",
        BASE + "C%3A%5CWindows%5Cwin.png",
        BASE + "storefront%5Cimg%5Clogo.jpg",
        BASE + "logo%00.png",
        BASE + "storefront/img/nope.png",
        BASE + "storefront/img",
        BASE + "shared/nav.js",
        "data:text/css,body{}",
        "file:///etc/passwd",
        "ftp://report.invalid/static/" + LOGO,
    ],
)
def test_everything_else_is_refused(url):
    with pytest.raises(assets.AssetRefused) as refused:
        assets.resolve(url)
    assert "report.invalid" not in str(refused.value)


def test_a_file_over_the_cap_is_refused(monkeypatch):
    monkeypatch.setattr(assets, "MAX_ASSET_BYTES", 10)
    with pytest.raises(assets.AssetRefused):
        assets.resolve(BASE + LOGO)


def test_a_suspicious_path_from_the_finders_is_refused(monkeypatch):
    def suspicious(path):
        raise SuspiciousFileOperation("outside the root")

    monkeypatch.setattr(finders, "find", suspicious)
    with pytest.raises(assets.AssetRefused):
        assets.resolve(BASE + LOGO)


# --- clients ----------------------------------------------------------------


def test_importing_the_client_does_not_import_weasyprint():
    code = (
        "import sys, integrations.pdf, integrations.pdf.weasy; "
        "assert 'weasyprint' not in sys.modules"
    )
    result = subprocess.run(  # noqa: S603 (our own interpreter, fixed code)
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("error", [OSError, ImportError])
def test_a_missing_engine_is_unavailable(monkeypatch, error):
    real_import = builtins.__import__

    def broken(name, *args, **kwargs):
        if name == "weasyprint":
            raise error("cannot load library 'gobject-2.0-0'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", broken)
    renderer = weasy.WeasyPdfRenderer()
    assert renderer.available() is False
    with pytest.raises(PdfUnavailable) as failure:
        renderer.render("<p>x</p>")
    assert str(failure.value) == error.__name__


def test_an_engine_error_carries_the_class_name_only(monkeypatch):
    def explode(**kwargs):
        raise ValueError("Mario Rossi, via Roma 1")

    engine = SimpleNamespace(HTML=explode)
    monkeypatch.setattr(weasy, "_load", lambda: (engine, None))
    monkeypatch.setattr(weasy, "_fetcher", lambda urls: None)
    with pytest.raises(PdfError) as failure:
        weasy.WeasyPdfRenderer().render("<p>Mario Rossi</p>")
    assert str(failure.value) == "ValueError"
    assert failure.value.__suppress_context__ and failure.value.__cause__ is None
    assert not isinstance(failure.value, PdfUnavailable)


def test_the_test_settings_use_the_fake():
    renderer = get_pdf_renderer()
    assert renderer.render("<p>one</p>").startswith(b"%PDF-")
    assert FakePdfRenderer.rendered == ["<p>one</p>"]
    FakePdfRenderer.fail = PdfUnavailable
    with pytest.raises(PdfUnavailable):
        renderer.render("<p>two</p>")


def test_the_fake_is_refused_outside_the_tests(settings):
    settings.PDF_FAKE_ALLOWED = False
    with pytest.raises(PdfUnavailable):
        get_pdf_renderer()


def test_the_setting_chooses_the_renderer(settings):
    settings.PDF_RENDERER = "integrations.pdf.weasy.WeasyPdfRenderer"
    assert isinstance(get_pdf_renderer(), weasy.WeasyPdfRenderer)


# --- real render (skipped without the native libraries) ---------------------

REFUSED = {
    "http://127.0.0.1:9/import.css",
    "file:///etc/passwd",
    "http://127.0.0.1:9/x.png",
    "file:///etc/hosts",
}
DOCUMENT = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>NR-2026-000021</title>
<link rel="stylesheet" href="/static/storefront/css/fonts.css?v=abc">
<style>
@import url(http://127.0.0.1:9/import.css);
@font-face { font-family: "Leak"; src: url(file:///etc/passwd); }
body { font-family: "Inter"; } h2 { font-family: "Leak"; }
</style>
<link rel="attachment" href="file:///etc/hosts">
</head><body>
<img src="/static/storefront/img/logo-120.webp" alt="">
<img src="http://127.0.0.1:9/x.png" alt="">
<h2>Heading</h2>
<p>NR-2026-000021</p>
</body></html>
"""


def _require_weasyprint():
    # Not importorskip: a missing native library raises OSError, not ImportError.
    # Through the client's loader, never a bare import: it keeps Pillow's settings unchanged
    # for the rest of the test run.
    try:
        weasy._load()
    except PdfUnavailable as exc:
        pytest.skip(f"WeasyPrint cannot load here ({exc})")


def test_real_render_reads_static_files_only(monkeypatch):
    _require_weasyprint()
    from pypdf import PdfReader
    from weasyprint.urls import URLFetcher

    served: set[str] = set()
    refused: set[str] = set()
    io_attempts: list[str] = []
    resolve = assets.resolve

    def spy(url):
        try:
            asset = resolve(url)
        except assets.AssetRefused:
            refused.add(url)
            raise
        served.add(url.split("?")[0])
        return asset

    def record(*args, **kwargs):
        io_attempts.append("io")
        raise OSError("no I/O in this test")

    monkeypatch.setattr(assets, "resolve", spy)
    monkeypatch.setattr(socket.socket, "connect", record)
    monkeypatch.setattr(socket, "getaddrinfo", record)
    monkeypatch.setattr(URLFetcher, "fetch", record)  # the library's own handlers

    pdf = weasy.WeasyPdfRenderer().render(DOCUMENT)

    assert pdf.startswith(b"%PDF-")
    assert {BASE + "storefront/css/fonts.css", BASE + FONT, BASE + LOGO} <= served
    assert refused >= REFUSED
    assert not served & REFUSED
    assert io_attempts == []
    reader = PdfReader(io.BytesIO(pdf))
    page = reader.pages[0]
    assert "NR-2026-000021" in page.extract_text()
    fonts = page["/Resources"]["/Font"]
    assert any("Inter" in fonts[name]["/BaseFont"] for name in fonts)
    assert page["/Resources"]["/XObject"], "the logo is in the page"
    assert not reader.attachments


def test_rendering_leaves_pillow_strict_about_truncated_uploads():
    _require_weasyprint()
    code = (
        "from PIL import ImageFile; from integrations.pdf.weasy import WeasyPdfRenderer; "
        "WeasyPdfRenderer().render('<p>ok</p>'); assert ImageFile.LOAD_TRUNCATED_IMAGES is False"
    )
    result = subprocess.run(  # noqa: S603 (our own interpreter, fixed code)
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
