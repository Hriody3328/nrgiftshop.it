"""Seed the singleton settings row and the three shipping methods (reverse: no-op)."""

from decimal import Decimal

from django.db import migrations


def seed(apps, schema_editor):
    ShopSettings = apps.get_model("shop", "ShopSettings")
    ShippingMethod = apps.get_model("shop", "ShippingMethod")
    # Field defaults are the seed values (free from 60.00, deposit 30 %, min 10.00, A/B/C on).
    ShopSettings.objects.get_or_create(pk=1)
    methods = [
        ("standard", "Spedizione standard", "Standard shipping", Decimal("5.90"), 0),
        ("express", "Spedizione express", "Express shipping", Decimal("9.90"), 1),
        ("pickup", "Ritiro in negozio", "Pickup in store", Decimal("0.00"), 2),
    ]
    for code, name_it, name_en, fee, sort in methods:
        ShippingMethod.objects.get_or_create(
            code=code,
            defaults={"name_it": name_it, "name_en": name_en, "fee": fee, "sort": sort},
        )


class Migration(migrations.Migration):
    dependencies = [("shop", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
