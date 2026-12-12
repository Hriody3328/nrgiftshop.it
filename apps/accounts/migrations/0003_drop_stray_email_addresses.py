from django.db import migrations
from django.db.models.functions import Lower


def drop_stray(apps, schema_editor):
    """Remove allauth EmailAddress rows that no longer match the user's own email: they could
    let an old address receive a reset link or pass a login lookup."""
    EmailAddress = apps.get_model("account", "EmailAddress")
    for row in EmailAddress.objects.select_related("user").annotate(e=Lower("email")):
        if row.e != (row.user.email or "").lower():
            row.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_user_username"),
        ("account", "0009_emailaddress_unique_primary_email"),
    ]

    operations = [migrations.RunPython(drop_stray, migrations.RunPython.noop)]
