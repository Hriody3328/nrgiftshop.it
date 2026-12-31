"""Content pages on the storefront (plan-009 slice B, AC8 and AC18)."""

import re
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.content.page_models import Page, PageKind
from apps.content.tests.page_helpers import image_row, system_page, version_row

pytestmark = pytest.mark.django_db

SYSTEM_PATHS = {
    "privacy": ("/it/privacy/", "/en/privacy/"),
    "cookie": ("/it/cookie/", "/en/cookie-policy/"),
    "terms": ("/it/condizioni-di-vendita/", "/en/terms-of-sale/"),
    "returns": ("/it/resi/", "/en/returns/"),
    "shipping": ("/it/spedizioni/", "/en/shipping/"),
    "faq": ("/it/faq/", "/en/faq/"),
    "about": ("/it/chi-siamo/", "/en/about/"),
    "corporate": ("/it/regali-aziendali/", "/en/corporate-gifts/"),
}
BUILTIN = ("privacy", "terms", "about")


def custom_page(slug: str = "news", **over: Any) -> Page:
    now = timezone.now()
    return Page.objects.create(
        kind=PageKind.CUSTOM, slug=slug, created_at=now, updated_at=now, **over
    )


def live(key: str, **over: Any) -> None:
    over.setdefault("title_en", f"{key} title")
    version_row(system_page(key), **over)


def get(client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, path
    return response.content.decode()


def assert_no_inline_code(html: str) -> None:
    assert not re.search(r"\sstyle\s*=", html)
    assert "hx-on" not in html
    assert not re.search(r"<script(?![^>]*src)(?![^>]*application/(?:ld\+)?json)", html)


@pytest.mark.parametrize("key", SYSTEM_PATHS)
def test_live_system_page_answers_in_both_languages(client, shop_settings, key):
    faq = [{"q_it": "Domanda?", "a_it": "<p>Risposta</p>"}] if key == "faq" else []
    live(key, title_it=f"Titolo {key}", faq=faq)
    for path, title in zip(SYSTEM_PATHS[key], (f"Titolo {key}", f"{key} title"), strict=True):
        html = get(client, path)
        assert f"<title>{title} — NR Gift Shop Firenze</title>" in html
        assert_no_inline_code(html)
        assert client.post(path).status_code == 405


@pytest.mark.parametrize("key", [k for k in SYSTEM_PATHS if k not in BUILTIN])
def test_without_a_version_the_page_is_404(client, shop_settings, key):
    for path in SYSTEM_PATHS[key]:
        assert client.get(path).status_code == 404


def test_scheduled_version_is_not_shown_yet(client, shop_settings):
    live("shipping", hours=24)
    assert client.get("/it/spedizioni/").status_code == 404


@pytest.mark.parametrize("key", BUILTIN)
def test_built_in_template_until_a_version_is_live(client, shop_settings, key):
    system_page(key)
    html = get(client, SYSTEM_PATHS[key][1])
    assert "pg-version" not in html and "pg-body" not in html


def test_legal_page_has_version_line_seller_box_and_live_fields(client, shop_settings):
    shop_settings.legal_name = "NR Srl"
    shop_settings.vat_number = "01234567890"
    shop_settings.return_window_days = 21
    shop_settings.save()
    live("returns", body_it="<p>Hai [return_window_days] giorni.</p>")
    html = get(client, "/it/resi/")
    assert "Versione 1 · in vigore dal " in html
    assert 'class="pg-seller"' in html and "NR Srl" in html and "01234567890" in html
    assert "Hai 21 giorni." in html
    assert "Version 1 · in force from " in get(client, "/en/returns/")


def test_plain_page_has_no_version_line_or_seller_box(client, shop_settings):
    live("shipping")
    html = get(client, "/it/spedizioni/")
    assert "pg-version" not in html and "pg-seller" not in html


def test_english_falls_back_to_italian_per_field(client, shop_settings):
    live("shipping", title_it="Spedizioni", title_en="", body_it="<p>Solo italiano</p>")
    html = get(client, "/en/shipping/")
    assert '<h1 lang="it">Spedizioni</h1>' in html
    assert '<div class="pg-body" lang="it"><p>Solo italiano</p>' in html


def test_meta_description_from_the_page_else_the_default(client, shop_settings):
    live("shipping", meta_it="Come spediamo")
    live("cookie")
    assert '<meta name="description" content="Come spediamo">' in get(client, "/it/spedizioni/")
    default = re.search(r'<meta name="description" content="([^"]+)">', get(client, "/it/cookie/"))
    assert default and default[1]


def test_faq_is_a_list_of_accordions(client, shop_settings):
    live("faq", faq=[{"q_it": "Quanto costa?", "a_it": "<p>Dipende</p>"}])
    html = get(client, "/en/faq/")
    assert '<details class="faq-item">' in html
    assert '<span class="faq-q" lang="it">Quanto costa?</span>' in html
    assert "<p>Dipende</p>" in html


def test_about_keeps_the_values_and_visit_blocks_and_shows_the_lead_image(client, shop_settings):
    image = image_row()
    live("about", title_it="La nostra bottega", lead_image=image)
    html = get(client, "/it/chi-siamo/")
    assert "La nostra bottega" in html and 'class="values"' in html and 'class="wrap about"' in html
    assert f'src="{image.file.url}"' in html and 'class="logo-big"' not in html


def test_corporate_page_ends_with_a_write_to_us_button(client, shop_settings):
    live("corporate")
    html = get(client, "/it/regali-aziendali/")
    assert 'href="/it/contatti/">Scrivici</a>' in html


def test_custom_page(client, shop_settings):
    version_row(custom_page(), title_it="Novità")
    for path in ("/it/pagine/news/", "/en/pages/news/"):
        html = get(client, path)
        assert "Novità" in html and "pg-seller" not in html
        assert_no_inline_code(html)


def test_unknown_or_unpublished_custom_page_is_404(client, shop_settings):
    custom_page("draft-only")
    for path in ("/it/pagine/draft-only/", "/en/pages/nothing/"):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize(
    ("it", "en"), [*SYSTEM_PATHS.values(), ("/it/pagine/news/", "/en/pages/news/")]
)
def test_hreflang_and_language_switch_point_to_the_translated_path(
    client, shop_settings, settings, it, en
):
    for key in SYSTEM_PATHS:
        live(key)
    version_row(custom_page())
    html = get(client, it)
    assert f'hreflang="en" href="{settings.SITE_URL}{en}"' in html
    assert f'hreflang="it" href="{settings.SITE_URL}{it}"' in html
    response = client.post("/i18n/setlang/", {"language": "en", "next": it})
    assert response.url == en


@pytest.mark.parametrize("path", ["/it/spedizioni/", "/it/condizioni-di-vendita/"])
def test_query_budget(client, shop_settings, path):
    """Settings, the version in force, the shell's pages and the menu terms."""
    live("shipping")
    live("terms")
    client.get(path)
    with CaptureQueriesContext(connection) as queries:
        get(client, path)
    sql = [q["sql"] for q in queries]
    assert sum("content_pageversion" in q for q in sql) == 2, sql
    assert sum("shop_shopsettings" in q for q in sql) == 1, sql
    assert len(sql) <= 6, sql
