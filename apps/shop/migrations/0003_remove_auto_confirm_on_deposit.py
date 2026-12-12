from django.db import migrations


class Migration(migrations.Migration):
    """A deposit never auto-confirms an order (decided 2026-12-12).

    Only a verified full PayPal payment confirms an order by itself, so the
    owner setting is gone.
    """

    dependencies = [
        ("shop", "0002_seed_defaults"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="shopsettings",
            name="auto_confirm_on_deposit",
        ),
    ]
