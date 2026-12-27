"""Links to the content pages in the shell (plan-009 slice B, AC9)."""

import re

import pytest

from apps.content.tests.page_helpers import system_page, version_row

from .test_content_pages import custom_page, get, live

pytestmark = pytest.mark.django_db


def column(html: str) -> list[str]:
    """The hrefs of the footer "Information" column ([] when it is hidden)."""
    found = re.search(r"<h5>(?:Informazioni|Information)</h5></summary><ul>(.*?)</ul>", html, re.S)
    return re.findall(r'href="([^"]+)"', found[1]) if found else []


def test_nothing_live_means_no_column_no_cookie_and_corporate_goes_to_contact(
    client, shop_settings
):
    html = get(client, "/it/privacy/")
    assert column(html) == [] and "Informazioni</h5>" not in html
    assert "/it/cookie/" not in html
    assert '<a href="/it/contatti/">Regali aziendali</a>' in html


def test_live_pages_are_linked(client, shop_settings):
    for key in ("returns", "shipping", "faq", "cookie", "corporate"):
        live(key)
    version_row(custom_page("news", in_footer=True), title_it="Novità")
    version_row(custom_page("hidden"))
    html = get(client, "/it/privacy/")
    assert column(html) == ["/it/faq/", "/it/spedizioni/", "/it/resi/", "/it/pagine/news/"]
    assert '<a href="/it/regali-aziendali/">Regali aziendali</a>' in html
    assert ' · <a href="/it/cookie/">Cookie</a>' in html
    assert '<a class="btn btn-line" href="/it/cookie/">Informativa sui cookie</a>' in html
    assert column(get(client, "/en/privacy/"))[0] == "/en/faq/"


def test_italian_title_on_the_english_footer_carries_its_language(client, shop_settings):
    version_row(system_page("faq"), title_it="Domande")
    assert '<a href="/en/faq/" lang="it">Domande</a>' in get(client, "/en/privacy/")


def test_column_shows_at_most_five_links(client, shop_settings):
    for key in ("returns", "shipping", "faq"):
        live(key)
    for n in range(4):
        version_row(custom_page(f"p{n}", in_footer=True))
    links = column(get(client, "/it/privacy/"))
    assert len(links) == 5
    assert links[-1] == "/it/pagine/p1/"
