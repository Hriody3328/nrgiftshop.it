"""The page editor's preview (plan-009 AC12): always 200, writes nothing, sanitised text in the
storefront partial."""

# ruff: noqa: F403

import html as htmllib
import re

import pytest
from django.urls import reverse

from apps.content.page_models import Page, PageImage, PageVersion
from apps.content.tests.page_helpers import ensure_system_pages, make_custom, system_page

from .stock_fixtures import *

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def pages_seeded(db):
    ensure_system_pages()


def preview(client, **data):
    response = client.post(reverse("portal:page_preview"), data)
    assert response.status_code == 200
    return response.content.decode()


def doc_of(markup: str) -> str:
    found = re.search(r'srcdoc="([^"]*)"', markup)
    assert found
    return htmllib.unescape(found[1])


def test_sanitised_text_in_the_storefront_partial(owner_client, shop_settings):
    markup = preview(
        owner_client,
        title_it="Titolo",
        title_en="Title",
        body_it='<p onclick="x()">Ciao [shop_name] [nope]</p><script>bad()</script>',
        body_en="<p>Hello</p>",
    )
    doc = doc_of(markup)
    assert "<h1>Titolo</h1>" in doc and f"Ciao {shop_settings.shop_name} [nope]" in doc
    assert "onclick" not in doc and "bad()" not in doc and "storefront/css/pages" in doc
    assert 'id="pg-warns" hx-swap-oob="innerHTML"' in markup
    assert "Unknown live field: [nope]" in markup
    english = doc_of(preview(owner_client, pv_lang="en", title_en="Title", body_en="<p>Hello</p>"))
    assert '<html lang="en">' in english and "Hello" in english


def test_writes_nothing(owner_client, owner):
    page = make_custom(owner)
    before = list(Page.objects.order_by("pk").values())
    preview(owner_client, page=str(page.pk), title_it="Altro", body_it="<p>x</p>", slug="z")
    assert list(Page.objects.order_by("pk").values()) == before
    assert not PageVersion.objects.exists() and not PageImage.objects.exists()


def test_a_shop_page_uses_its_shape(owner_client):
    page = system_page("faq")
    doc = doc_of(
        preview(
            owner_client,
            page=str(page.pk),
            title_it="FAQ",
            faq_pos="1",
            faq_q_it="Quando?",
            faq_q_en="",
            faq_a_it="<p>Subito</p>",
            faq_a_en="",
        )
    )
    assert "faq-item" in doc and "Quando?" in doc


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"page": "999999999999999999999"},
        {"page": "-1", "pv_lang": "xx", "lead_image": "nine"},
        {"faq_pos": ["a", "b"], "faq_q_it": "x"},
        {"body_it": "<p>" + "a" * 250_000, "title_it": "t" * 500},
        {"body_it": '<img src="/media/pages/' + "0" * 32 + '.webp">\x00'},
    ],
)
def test_junk_is_still_200(owner_client, data):
    preview(owner_client, **data)


def test_get_is_refused(owner_client):
    assert owner_client.get(reverse("portal:page_preview")).status_code == 405
