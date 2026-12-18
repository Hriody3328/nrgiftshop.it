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
    "login": ({}, "/it/accedi/", "/en/login/"),
    "account": ({}, "/it/account/", "/en/account/"),
    "account_profile": ({}, "/it/account/profilo/", "/en/account/profile/"),
    "account_addresses": ({}, "/it/account/indirizzi/", "/en/account/addresses/"),
    "account_address_new": ({}, "/it/account/indirizzi/nuovo/", "/en/account/addresses/new/"),
    "account_address_edit": (
        {"pk": 5},
        "/it/account/indirizzi/5/",
        "/en/account/addresses/5/",
    ),
    "account_address_delete": (
        {"pk": 5},
        "/it/account/indirizzi/5/elimina/",
        "/en/account/addresses/5/delete/",
    ),
    "account_address_default": (
        {"pk": 5},
        "/it/account/indirizzi/5/predefinito/",
        "/en/account/addresses/5/default/",
    ),
    "account_orders": ({}, "/it/account/ordini/", "/en/account/orders/"),
    "account_settings": ({}, "/it/account/impostazioni/", "/en/account/settings/"),
    "account_language": (
        {},
        "/it/account/impostazioni/lingua/",
        "/en/account/settings/language/",
    ),
    "account_newsletter": (
        {},
        "/it/account/impostazioni/newsletter/",
        "/en/account/settings/newsletter/",
    ),
    "account_signout_all": (
        {},
        "/it/account/impostazioni/esci-ovunque/",
        "/en/account/settings/sign-out-everywhere/",
    ),
    "account_confirm": ({}, "/it/account/conferma/", "/en/account/confirm/"),
    "account_export": ({}, "/it/account/privacy/esporta/", "/en/account/privacy/export/"),
    "account_delete": ({}, "/it/account/privacy/elimina/", "/en/account/privacy/delete/"),
    "order_reorder": (
        {"number": "NR-1"},
        "/it/ordine/NR-1/riordina/",
        "/en/order/NR-1/reorder/",
    ),
    "order_cancel_request": (
        {"number": "NR-1"},
        "/it/ordine/NR-1/richiesta-annullamento/",
        "/en/order/NR-1/cancel-request/",
    ),
    "order_receipt": (
        {"number": "NR-1"},
        "/it/ordine/NR-1/ricevuta/",
        "/en/order/NR-1/receipt/",
    ),
    "cart_coupon": ({}, "/it/carrello/codice/", "/en/cart/coupon/"),
    "cart_coupon_remove": ({}, "/it/carrello/codice/rimuovi/", "/en/cart/coupon/remove/"),
    "checkout_coupon": ({}, "/it/cassa/codice/", "/en/checkout/coupon/"),
    "checkout_coupon_remove": ({}, "/it/cassa/codice/rimuovi/", "/en/checkout/coupon/remove/"),
    "wishlist_sync": ({}, "/it/preferiti/sincronizza/", "/en/wishlist/sync/"),
    "wishlist_items": ({}, "/it/preferiti/articoli/", "/en/wishlist/items/"),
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


def test_new_account_strings_have_italian():
    with translation.override("it"):
        assert translation.gettext("Log in") != "Log in"
        assert translation.gettext("My orders") != "My orders"
