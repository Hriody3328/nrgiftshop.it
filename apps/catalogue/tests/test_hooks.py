"""T29: variant-created hook fires once per new variant (incl. seed); blockers see all ids."""

from io import StringIO

import pytest
from django.core.management import call_command

from apps.catalogue import hooks
from apps.catalogue.errors import InUseError
from apps.catalogue.models import Product, Variant
from apps.catalogue.services import options, products, variants

pytestmark = pytest.mark.django_db


def test_seed_fires_the_hook_once_per_variant():
    fired: list[int] = []
    hooks.register_variant_created(lambda v: fired.append(v.pk))
    call_command("seed_demo_catalogue", "--images=placeholder", stdout=StringIO())
    assert len(fired) == Variant.objects.count() == 52
    assert len(set(fired)) == len(fired)


def test_delete_blocker_receives_every_variant_id_of_the_product(owner, make_product):
    product = make_product()
    opt = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M", "L"])
    variants.generate_variants(product, actor=owner)
    expected = set(product.variants.values_list("pk", flat=True))
    assert len(expected) == 3
    seen: list[int] = []

    def blocker(ids):
        seen.extend(ids)
        return ["Used by an order."]

    hooks.register_delete_blocker(blocker)
    with pytest.raises(InUseError):
        products.delete_product(product, actor=owner)
    assert set(seen) == expected and len(seen) == 3
    assert Product.objects.filter(pk=product.pk).exists()
    assert opt.values.count() == 3


def test_delete_proceeds_when_no_blocker_objects(owner, make_product):
    product = make_product()
    hooks.register_delete_blocker(lambda ids: [])
    products.delete_product(product, actor=owner)
    assert not Product.objects.filter(pk=product.pk).exists()
