"""plan-012 Q4: migration 0003 makes flowers, pastry and food products not returnable."""

import pytest
from django.core.management import call_command

from apps.catalogue.models import Category, Product


@pytest.mark.django_db(transaction=True)
def test_perishable_products_become_not_returnable(make_product):
    slugs = ("fiori", "pasticceria", "gastronomia", "casa")
    try:
        call_command("migrate", "catalogue", "0002", verbosity=0)
        products = {}
        for slug in slugs:
            product = make_product(f"Thing {slug}")
            category, _ = Category.objects.get_or_create(slug=slug, defaults={"name_it": slug})
            Product.objects.filter(pk=product.pk).update(category=category, returnable=True)
            products[slug] = product.pk
        call_command("migrate", "catalogue", verbosity=0)
        returnable = {slug: Product.objects.get(pk=pk).returnable for slug, pk in products.items()}
        assert returnable == {
            "fiori": False,
            "pasticceria": False,
            "gastronomia": False,
            "casa": True,
        }
        # the reverse changes nothing
        call_command("migrate", "catalogue", "0002", verbosity=0)
        assert not Product.objects.get(pk=products["fiori"]).returnable
    finally:
        call_command("migrate", verbosity=0)
