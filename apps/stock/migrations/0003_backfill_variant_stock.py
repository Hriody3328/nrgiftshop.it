from django.db import migrations


def backfill(apps, schema_editor):
    """One zero counter row per existing variant (additive, idempotent)."""
    Variant = apps.get_model("catalogue", "Variant")
    VariantStock = apps.get_model("stock", "VariantStock")
    VariantStock.objects.bulk_create(
        [VariantStock(variant_id=pk) for pk in Variant.objects.values_list("pk", flat=True)],
        ignore_conflicts=True,
        batch_size=1000,
    )


class Migration(migrations.Migration):
    dependencies = [("stock", "0002_db_guards"), ("catalogue", "0001_initial")]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
