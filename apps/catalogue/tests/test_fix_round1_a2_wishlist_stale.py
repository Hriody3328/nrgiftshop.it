"""Fix round 1 / A1: wishlist writes re-check the live customer on the locked user row."""

import pytest

from apps.accounts.models import User
from apps.accounts.privacy_services import erase_customer
from apps.catalogue.models import Product, Variant, WishlistItem
from apps.catalogue.services import wishlist

pytestmark = pytest.mark.django_db


@pytest.fixture
def live_product(make_product) -> Product:
    product = make_product("Rosa")
    Product.objects.filter(pk=product.pk).update(active=True)
    Variant.objects.filter(product=product).update(active=True)
    return product


@pytest.fixture
def stale(customer):
    held = User.objects.get(pk=customer.pk)
    assert erase_customer(customer).done
    assert held.is_active and held.erased_at is None  # the stale copy still looks live
    return held


def test_add_merge_remove_refused_for_a_stale_user(stale, live_product):
    with pytest.raises(wishlist.NotCustomer):
        wishlist.add(stale, live_product.pk)
    with pytest.raises(wishlist.NotCustomer):
        wishlist.merge(stale, [live_product.pk])
    with pytest.raises(wishlist.NotCustomer):
        wishlist.remove(stale, live_product.pk)
    assert not WishlistItem.objects.filter(user_id=stale.pk).exists()


def test_a_live_customer_still_works(customer, live_product):
    assert wishlist.add(customer, live_product.pk) == [live_product.pk]
