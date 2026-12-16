"""T13-T14: server wishlist services (plan-007 F16)."""

import pytest
from django.db import IntegrityError, transaction

from apps.catalogue.models import Product, Variant, WishlistItem
from apps.catalogue.services import wishlist
from apps.catalogue.wishlist_selectors import ids_for

pytestmark = pytest.mark.django_db


@pytest.fixture
def make_product(make_product):
    """Override: every product is public (active product + active priced variant)."""

    def _make(name="Rosa", **kw) -> Product:
        product = make_product(name, **kw)
        Product.objects.filter(pk=product.pk).update(active=True)
        Variant.objects.filter(product=product).update(active=True)
        return product

    return _make


@pytest.fixture
def hidden(make_product) -> Product:
    product = make_product("Nascosto")
    Product.objects.filter(pk=product.pk).update(active=False)
    return product


def test_merge_keeps_public_ids_only(customer, make_product, hidden):
    a, b = make_product("A"), make_product("B")
    result = wishlist.merge(customer, [a.pk, hidden.pk, 999999, b.pk])
    assert set(result) == {a.pk, b.pk}
    assert result[0] == a.pk  # first of the guest list is the newest


def test_merge_is_idempotent(customer, make_product):
    a, b = make_product("A"), make_product("B")
    first = wishlist.merge(customer, [a.pk, b.pk, a.pk])
    second = wishlist.merge(customer, [a.pk, b.pk])
    assert first == second
    assert WishlistItem.objects.filter(user=customer).count() == 2


def test_merge_caps_at_100_newest(customer, make_product):
    prods = [make_product(f"P{i}") for i in range(105)]
    ids = [p.pk for p in prods]  # newest first
    result = wishlist.merge(customer, ids)
    assert result == ids[:100]
    assert WishlistItem.objects.filter(user=customer).count() == 100


def test_add_and_remove(customer, make_product):
    a, b = make_product("A"), make_product("B")
    assert wishlist.add(customer, a.pk) == [a.pk]
    assert wishlist.add(customer, b.pk) == [b.pk, a.pk]
    assert wishlist.add(customer, a.pk) == [b.pk, a.pk]  # idempotent
    assert wishlist.remove(customer, a.pk) == [b.pk]
    assert wishlist.remove(customer, a.pk) == [b.pk]  # absent id is fine
    assert ids_for(customer.pk) == [b.pk]


def test_add_non_public_or_unknown_raises(customer, hidden):
    with pytest.raises(wishlist.WishlistProductNotFound):
        wishlist.add(customer, hidden.pk)
    with pytest.raises(wishlist.WishlistProductNotFound):
        wishlist.add(customer, 999999)
    assert not WishlistItem.objects.exists()


def test_add_at_limit_raises_wishlist_full(customer, make_product):
    ids = [make_product(f"P{i}").pk for i in range(100)]
    wishlist.merge(customer, ids)
    extra = make_product("Extra")
    with pytest.raises(wishlist.WishlistFull):
        wishlist.add(customer, extra.pk)
    assert wishlist.add(customer, ids[0]) == ids_for(customer.pk)  # already in: no error


def test_lists_are_per_user(customer, owner, make_product):
    a = make_product("A")
    wishlist.add(customer, a.pk)
    assert ids_for(owner.pk) == []


def test_db_unique_user_product(customer, make_product):
    a = make_product("A")
    WishlistItem.objects.create(user=customer, product=a)
    with pytest.raises(IntegrityError), transaction.atomic():
        WishlistItem.objects.create(user=customer, product=a)
