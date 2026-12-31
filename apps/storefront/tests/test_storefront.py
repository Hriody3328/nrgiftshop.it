import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

BASE = Path(settings.BASE_DIR)
INLINE_SCRIPT = re.compile(
    r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>", re.I
)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)

# The shell reads ShopSettings and the nav terms, so every page test needs the database.
pytestmark = pytest.mark.django_db


# T01
@pytest.mark.parametrize(
    ("accept", "expected"),
    [("it", "/it/"), ("en-GB", "/en/"), ("fr", "/it/"), ("", "/it/")],
)
def test_root_redirects_by_accept_language(client, accept, expected):
    headers = {"headers": {"Accept-Language": accept}} if accept else {}
    response = client.get("/", **headers)
    assert response.status_code == 302
    assert response["Location"] == expected


# T02
def test_language_cookie_wins_over_accept_language(client):
    client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
    response = client.get("/", headers={"Accept-Language": "it"})
    assert response["Location"] == "/en/"


def test_setlang_sets_cookie_and_switches_prefix(client):
    response = client.post("/i18n/setlang/", {"language": "en", "next": "/it/"})
    assert response.status_code == 302
    assert response["Location"] == "/en/"
    assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "en"


def test_setlang_rejects_offsite_next(client):
    response = client.post("/i18n/setlang/", {"language": "en", "next": "https://evil.example/x"})
    assert response.status_code == 302
    assert "evil.example" not in response["Location"]


# T03
@pytest.mark.parametrize("code", ["it", "en"])
def test_hreflang_tags_for_both_languages(client, code):
    html = client.get(f"/{code}/").content.decode()
    assert f'<link rel="alternate" hreflang="it" href="{settings.SITE_URL}/it/">' in html
    assert f'<link rel="alternate" hreflang="en" href="{settings.SITE_URL}/en/">' in html
    assert f'hreflang="x-default" href="{settings.SITE_URL}/it/"' in html
    assert f'<html lang="{code}">' in html


def test_language_switch_posts_to_set_language(client):
    html = client.get("/it/").content.decode()
    assert f'action="{reverse("set_language")}"' in html
    assert 'name="next" value="/it/"' in html
    assert 'name="language" value="en"' in html


# T19 (storefront part)
@pytest.mark.parametrize("path", ["/it/", "/en/"])
def test_storefront_has_csp_and_no_inline_code(client, path):
    response = client.get(path)
    assert response.status_code == 200
    csp = response["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    html = response.content.decode()
    assert not INLINE_SCRIPT.search(html)
    assert not STYLE_ATTR.search(html)
    assert "fonts.googleapis.com" not in html


def test_storefront_templates_have_no_inline_script_or_style():
    files = [
        *(BASE / "templates/storefront").rglob("*.html"),
        BASE / "templates/partials/hreflang.html",
    ]
    files += [BASE / "templates/404.html", BASE / "templates/500.html"]
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert not INLINE_SCRIPT.search(text), f
        assert not STYLE_ATTR.search(text), f


def test_404_page_renders_without_hreflang(client):
    response = client.get("/it/does-not-exist/")
    assert response.status_code == 404
    assert b'hreflang="it"' not in response.content
