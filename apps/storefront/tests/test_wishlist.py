"""plan-003 F10, W1-W3, Q2: the wishlist page shell and the cards fragment."""

import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.catalogue.models import Product, Variant
from apps.catalogue.services import products
from apps.stock.services._common import SYSTEM
from apps.stock.services.purchases import LineInput, receive_purchase
from apps.storefront.forms_wishlist import MAX_IDS, WishlistQueryForm

pytestmark = pytest.mark.django_db


@pytest.fixture
def make_live(make_user, make_category):
    owner = make_user("owner@example.test", "owner")
    cat = make_category("fiori", "Fiori", name_en="Flowers")

    def _make(name, *, qty=5, **fields) -> Product:
        product = products.create_product(
            actor=owner, category=cat, name_it=name, price=Decimal("10.00")
        )
        Product.objects.filter(pk=product.pk).update(**{"active": True, **fields})
        variant = Variant.objects.get(product=product)
        Variant.objects.filter(pk=variant.pk).update(active=True)
        if qty:
            receive_purchase(
                actor=SYSTEM,
                entry_key=uuid.uuid4(),
                supplier_id=None,
                date=timezone.localdate(),
                lines=[LineInput(variant.pk, qty, Decimal("1.00"))],
            )
        return product

    return _make


def _ids(ids) -> str:
    return ",".join(str(i) for i in ids)


def _names(html: str, products_) -> list[str]:
    found = [(html.index(p.name_it), p.name_it) for p in products_ if p.name_it in html]
    return [n for _, n in sorted(found)]


def test_page_shell_has_the_hooks_wishlist_js_needs(client, shop_settings):
    html = client.get("/en/wishlist/").content.decode()
    assert 'data-src="/en/wishlist/cards/"' in html
    assert "data-wishlist-empty" in html
    assert "nojs-only" in html and "Turn on JavaScript" in html
    assert "<noscript" not in html


def test_italian_page_path(client, shop_settings):
    assert client.get("/it/preferiti/").status_code == 200
    assert client.get("/it/preferiti/schede/?ids=1").status_code == 200


# W1: order kept
def test_cards_keep_the_given_order(client, shop_settings, make_live):
    a, b, c = make_live("Aaa"), make_live("Bbb"), make_live("Ccc")
    html = client.get(f"/en/wishlist/cards/?ids={_ids([c.pk, a.pk, b.pk])}").content.decode()
    assert _names(html, [a, b, c]) == ["Ccc", "Aaa", "Bbb"]
    assert f'data-wish="{a.pk}"' in html


# W2: capped at 100, non-ints ignored
def test_non_integers_and_duplicates_are_ignored(client, shop_settings, make_live):
    a = make_live("Aaa")
    html = client.get(
        f"/en/wishlist/cards/?ids=abc,,-5,0,1.5,{a.pk},{a.pk},%3Cb%3E"
    ).content.decode()
    assert html.count(f'data-wish="{a.pk}"') == 1


def test_form_caps_at_100_and_keeps_order():
    form = WishlistQueryForm({"ids": _ids(range(1, 250))})
    assert form.is_valid()
    assert form.cleaned_data["ids"] == list(range(1, MAX_IDS + 1))
    form = WishlistQueryForm({"ids": "9,x,3, 9 ,4294967296000000000000,7"})
    assert form.is_valid() and form.cleaned_data["ids"] == [9, 3, 7]
    assert WishlistQueryForm({}).is_valid()


def test_missing_or_empty_ids_return_nothing(client, shop_settings):
    for url in ("/en/wishlist/cards/", "/en/wishlist/cards/?ids=", "/en/wishlist/cards/?ids=zz"):
        res = client.get(url)
        assert res.status_code == 200 and res.content.strip() == b""


# W3 / P1: inactive dropped
def test_inactive_and_hidden_products_are_dropped(client, shop_settings, make_live, make_category):
    ok = make_live("Visible")
    off = make_live("Off")
    Product.objects.filter(pk=off.pk).update(active=False)
    cat = make_category("spenta", "Spenta", active=False)
    hidden = make_live("Hidden")
    Product.objects.filter(pk=hidden.pk).update(category=cat)
    nov = make_live("No variant")
    Variant.objects.filter(product=nov).update(active=False)
    html = client.get(f"/en/wishlist/cards/?ids={_ids([off.pk, hidden.pk, nov.pk, ok.pk, 99999])}")
    body = html.content.decode()
    assert "Visible" in body
    for name in ("Off", "Hidden", "No variant"):
        assert f">{name}<" not in body


def test_sold_out_shows_ribbon(client, shop_settings, make_live):
    p = make_live("Empty", qty=0)
    body = client.get(f"/en/wishlist/cards/?ids={p.pk}").content.decode()
    assert "pc-ribbon" in body and "Sold out" in body


def test_cards_query_count_is_fixed(
    client, shop_settings, make_live, django_assert_max_num_queries
):
    few = [make_live(f"F{i}") for i in range(2)]
    with django_assert_max_num_queries(5):
        client.get(f"/en/wishlist/cards/?ids={_ids(p.pk for p in few)}")
    many = few + [make_live(f"M{i}") for i in range(25)]
    with django_assert_max_num_queries(5):
        client.get(f"/en/wishlist/cards/?ids={_ids(p.pk for p in many)}")
