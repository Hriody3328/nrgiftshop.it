"""plan-003 F6, F11: About and Privacy pages (template text)."""

import re

import pytest

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "path",
    [
        "/it/chi-siamo/",
        "/en/about/",
        "/it/privacy/",
        "/en/privacy/",
        "/it/condizioni-di-vendita/",
        "/en/terms-of-sale/",
    ],
)
def test_pages_render_without_inline_code(client, shop_settings, path):
    res = client.get(path)
    html = res.content.decode()
    assert res.status_code == 200
    assert not re.search(r"\sstyle\s*=", html)
    assert "hx-on" not in html
    assert not re.search(r"<script(?![^>]*src)(?![^>]*application/(?:ld\+)?json)", html)


def test_about_has_no_demo_makers_or_fake_stats(client, shop_settings):
    html = client.get("/en/about/").content.decode()
    main = (
        html.split("<main", 1)[1].split("</main>", 1)[0].lower()
    )  # no CSRF token: it can hold "46"
    main = re.sub(r"\?v=\w+", "", main)  # nor a file digest
    for fake in ("Ceramiche Nove", "46", "2019", "unsplash", "artisans"):
        assert fake.lower() not in main
    assert "A gift shop, not a warehouse" in html


def test_about_shows_settings_address_and_hours(client, shop_settings):
    shop_settings.address_street = "Via Roma 1"
    shop_settings.address_city = "Firenze"
    shop_settings.opening_hours_en = "Mon-Sat 10-19"
    shop_settings.save()
    html = client.get("/en/about/").content.decode()
    assert "Via Roma 1" in html and "Mon-Sat 10-19" in html


def test_privacy_names_the_controller_purpose_and_retention(client, shop_settings):
    shop_settings.legal_name = "NR Srl"
    shop_settings.vat_number = "01234567890"
    shop_settings.email = "shop@example.test"
    shop_settings.save()
    html = client.get("/en/privacy/").content.decode()
    assert "NR Srl" in html and "01234567890" in html
    assert 'href="mailto:shop@example.test"' in html
    assert "answer your message" in html
    assert "24 months" in html
    assert 'href="/en/contact/"' in html


def test_privacy_falls_back_to_the_shop_name_and_hides_empty_fields(client, shop_settings):
    shop_settings.legal_name = ""
    shop_settings.save()
    html = client.get("/en/privacy/").content.decode()
    assert shop_settings.shop_name in html
    assert "P.IVA" not in html.split("Who is responsible")[1].split("What we collect")[0]
    assert "mailto:" not in html.split("Who is responsible")[1].split("What we collect")[0]


def test_terms_page_has_the_draft_banner_and_settings_values(client, shop_settings):
    shop_settings.legal_name = "NR Srl"
    shop_settings.ab_expiry_minutes = 25
    shop_settings.c_expiry_hours = 36
    shop_settings.save()
    html = client.get("/en/terms-of-sale/").content.decode()
    assert 'id="terms-draft"' in html and "DRAFT" in html
    assert "NR Srl" in html and "25 minutes" in html and "36 hours" in html
    assert client.get("/it/condizioni-di-vendita/").status_code == 200
    assert client.post("/en/terms-of-sale/").status_code == 405


def test_footer_links_to_the_terms(client, shop_settings):
    assert 'href="/en/terms-of-sale/"' in client.get("/en/privacy/").content.decode()
