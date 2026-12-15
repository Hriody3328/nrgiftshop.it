import pytest
from django.urls import resolve, reverse, translate_url
from django.utils import translation

ROUTES = {
    "home_new": ({}, "/it/novita/", "/en/new-arrivals/"),
    "shop": ({}, "/it/negozio/", "/en/shop/"),
    "search_suggest": ({}, "/it/cerca/suggerimenti/", "/en/search/suggest/"),
    "product": ({"slug": "rosa"}, "/it/prodotto/rosa/", "/en/product/rosa/"),
    "about": ({}, "/it/chi-siamo/", "/en/about/"),
    "contact": ({}, "/it/contatti/", "/en/contact/"),
    "wishlist": ({}, "/it/preferiti/", "/en/wishlist/"),
    "wishlist_cards": ({}, "/it/preferiti/schede/", "/en/wishlist/cards/"),
    "privacy": ({}, "/it/privacy/", "/en/privacy/"),
    "terms": ({}, "/it/condizioni-di-vendita/", "/en/terms-of-sale/"),
}


@pytest.mark.parametrize(("name", "case"), ROUTES.items())
def test_reverse_is_translated_per_language(name, case):
    kwargs, it_path, en_path = case
    with translation.override("it"):
        assert reverse(f"storefront:{name}", kwargs=kwargs) == it_path
    with translation.override("en"):
        assert reverse(f"storefront:{name}", kwargs=kwargs) == en_path


@pytest.mark.parametrize(("name", "case"), ROUTES.items())
def test_each_path_resolves_to_its_route(name, case):
    kwargs, it_path, en_path = case
    for lang, path in (("it", it_path), ("en", en_path)):
        with translation.override(lang):
            match = resolve(path)
        assert match.view_name == f"storefront:{name}"
        assert match.kwargs == kwargs


def test_home_is_the_language_root():
    with translation.override("it"):
        assert reverse("storefront:home") == "/it/"
    with translation.override("en"):
        assert reverse("storefront:home") == "/en/"


def test_translate_url_switches_the_route():
    # set_language runs after LocaleMiddleware activated the language of the URL
    with translation.override("it"):
        assert translate_url("/it/negozio/?cat=box-regalo", "en") == "/en/shop/?cat=box-regalo"
    with translation.override("en"):
        assert translate_url("/en/about/", "it") == "/it/chi-siamo/"


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/it/negozio/", "/en/shop/", "/it/contatti/", "/en/contact/"])
def test_translated_routes_answer_200(client, path):
    assert client.get(path).status_code == 200


@pytest.mark.django_db
def test_other_language_path_is_not_found(client):
    assert client.get("/it/shop/").status_code == 404
    assert client.get("/en/negozio/").status_code == 404


@pytest.mark.django_db
def test_shop_accepts_language_neutral_query_keys(client):
    assert client.get("/it/negozio/?cat=box-regalo&sort=price").status_code == 200
    assert client.get("/en/shop/?cat=box-regalo&sort=price").status_code == 200
