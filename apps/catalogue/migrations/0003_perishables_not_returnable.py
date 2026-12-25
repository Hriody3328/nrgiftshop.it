"""plan-012 Q4: flowers, pastry and food cannot be returned. A data-only step: it overwrites a
True the owner may have set on those products (the count is logged). Reverse does nothing.
"""

import logging

from django.db import migrations

logger = logging.getLogger(__name__)

PERISHABLE_SLUGS = ("fiori", "pasticceria", "gastronomia")


def _not_returnable(apps, schema_editor):
    product = apps.get_model("catalogue", "Product")
    count = (
        product.objects.using(schema_editor.connection.alias)
        .filter(category__slug__in=PERISHABLE_SLUGS, returnable=True)
        .update(returnable=False)
    )
    logger.info("catalogue 0003: %s perishable product(s) set to not returnable", count)


class Migration(migrations.Migration):
    dependencies = [("catalogue", "0002_wishlistitem")]

    operations = [migrations.RunPython(_not_returnable, migrations.RunPython.noop)]
