# ruff: noqa: E402  (Django must be set up before the app imports)
"""Seed for the variant tests of test_storefront_ui.py and the cart tests of test_cart_ui.py: one
product with two sizes to buy and one sold out, each with its photo, and stock for the ring.

Run it against the e2e database only; it refuses any other. Safe to repeat.
"""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import django

django.setup()

from django.db import connection

from apps.accounts.models import User
from apps.catalogue.models import (
    OptionValue,
    Product,
    ProductImage,
    ProductOption,
    Variant,
)
from apps.orders.tests.svc import stock_up

SLUG = "zz-e2e-taglie"

if "e2e" not in str(connection.settings_dict["NAME"]):
    sys.exit("this seed runs on the e2e database only")

owner = User.objects.get(email="e2e-owner@example.it")
ring = Variant.objects.filter(product__slug_it="anello-solitario").first()
if ring is not None:
    stock_up(owner, ring, 20)

if not Product.objects.filter(slug_it=SLUG).exists():
    photos = list(ProductImage.objects.exclude(image="").order_by("pk")[:3])
    product = Product.objects.create(
        slug_it=SLUG,
        slug_en=f"{SLUG}-en",
        name_it="ZZ Taglie",
        name_en="ZZ Sizes",
        category=photos[0].product.category,
        active=True,
        is_bestseller_pin=True,
    )
    option = ProductOption.objects.create(product=product, position=1, name_it="Taglia")
    for i, (size, price) in enumerate((("S", "20.00"), ("M", "30.00"), ("L", "40.00"))):
        image = ProductImage.objects.create(
            product=product,
            image=photos[i].image.name,
            thumb=photos[i].thumb.name,
            width=photos[i].width,
            height=photos[i].height,
            sort=i,
        )
        Variant.objects.create(
            product=product,
            sku=f"ZZ-SIZE-{size}",
            value1=OptionValue.objects.create(option=option, value_it=size, sort=i),
            price=Decimal(price),
            image=image,
            is_default=i == 0,
            active=True,
        )
for size in ("S", "M"):  # L stays sold out
    stock_up(owner, Variant.objects.get(sku=f"ZZ-SIZE-{size}"), 20)
print("SEED_JSON {}")
