"""plan-018: purchase numbers, the bill total, the payment state and the supplier payments.

Order matters. The number column is added empty, the purchases made before it are numbered in
id order (Rome year of their creation), the sequence is moved past them, and only then does the
column become NOT NULL with its default. Old purchases get `pay_state = untracked` (no payment
was ever recorded for them); new ones start at `unpaid` through the model default.
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

NUMBER_SQL = """
CREATE SEQUENCE stock_purchase_number_seq AS bigint START 1;
-- "ACQ-<year>-<at least 6 digits>". The year (Rome) is display only. Zero-padding by hand:
-- lpad() would cut a number longer than 6 digits. Used by the backfill and by new rows alike.
CREATE FUNCTION stock_purchase_format_number(n bigint, at timestamptz) RETURNS varchar AS $$
    SELECT 'ACQ-' || to_char(at AT TIME ZONE 'Europe/Rome', 'YYYY') || '-'
        || repeat('0', greatest(6 - length(n::text), 0)) || n::text
$$ LANGUAGE sql STABLE;
CREATE FUNCTION stock_purchase_next_number() RETURNS varchar AS $$
    SELECT stock_purchase_format_number(nextval('stock_purchase_number_seq'), now())
$$ LANGUAGE sql VOLATILE;
"""
NUMBER_SQL_REVERSE = """
DROP FUNCTION IF EXISTS stock_purchase_next_number();
DROP FUNCTION IF EXISTS stock_purchase_format_number(bigint, timestamptz);
DROP SEQUENCE IF EXISTS stock_purchase_number_seq;
"""

BACKFILL_SQL = """
UPDATE stock_purchase p
SET number = stock_purchase_format_number(s.n, p.created_at)
FROM (SELECT id, row_number() OVER (ORDER BY id) AS n FROM stock_purchase) s
WHERE p.id = s.id;
-- setval(.., 0) is out of range: on an empty table the next value stays 1.
SELECT setval('stock_purchase_number_seq', GREATEST(c, 1), c > 0)
FROM (SELECT count(*) AS c FROM stock_purchase) t;
"""

GUARDS_SQL = """
-- the number of a purchase never changes
CREATE FUNCTION stock_purchase_number_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.number IS DISTINCT FROM OLD.number THEN
        RAISE EXCEPTION 'stock_purchase.number cannot change'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_purchase_number_fixed BEFORE UPDATE ON stock_purchase
    FOR EACH ROW EXECUTE FUNCTION stock_purchase_number_fixed();

-- payments are append-only: only the void columns may change, and only once
CREATE FUNCTION stock_purchasepayment_void_only() RETURNS trigger AS $$
BEGIN
    IF OLD.voided_at IS NOT NULL THEN
        RAISE EXCEPTION 'a voided supplier payment cannot change'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (to_jsonb(NEW) - 'voided_at' - 'voided_by_id' - 'void_reason')
        IS DISTINCT FROM (to_jsonb(OLD) - 'voided_at' - 'voided_by_id' - 'void_reason') THEN
        RAISE EXCEPTION 'supplier payments can only be voided'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_purchasepayment_void_only BEFORE UPDATE ON stock_purchasepayment
    FOR EACH ROW EXECUTE FUNCTION stock_purchasepayment_void_only();
CREATE TRIGGER stock_purchasepayment_no_delete BEFORE DELETE ON stock_purchasepayment
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();
"""
GUARDS_SQL_REVERSE = """
DROP TRIGGER IF EXISTS stock_purchasepayment_no_delete ON stock_purchasepayment;
DROP TRIGGER IF EXISTS stock_purchasepayment_void_only ON stock_purchasepayment;
DROP FUNCTION IF EXISTS stock_purchasepayment_void_only();
DROP TRIGGER IF EXISTS stock_purchase_number_fixed ON stock_purchase;
DROP FUNCTION IF EXISTS stock_purchase_number_fixed();
"""

PAY_STATES = [
    ("untracked", "Not tracked"),
    ("unpaid", "Not paid"),
    ("partial", "Part paid"),
    ("paid", "Paid"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("stock", "0005_reservation_guards"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # ---- the number ----------------------------------------------------------------------
        migrations.RunSQL(NUMBER_SQL, NUMBER_SQL_REVERSE),
        migrations.AddField(
            model_name="purchase",
            name="number",
            field=models.CharField(max_length=20, null=True),
        ),
        migrations.RunSQL(BACKFILL_SQL, migrations.RunSQL.noop),
        migrations.AlterField(
            model_name="purchase",
            name="number",
            field=models.CharField(
                db_default=models.Func(
                    function="stock_purchase_next_number", output_field=models.CharField()
                ),
                max_length=20,
                unique=True,
            ),
        ),
        # ---- bill total and payment state ----------------------------------------------------
        migrations.AddField(
            model_name="purchase",
            name="bill_total",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
        ),
        # existing rows become "untracked"; the model default for new rows is "unpaid"
        migrations.AddField(
            model_name="purchase",
            name="pay_state",
            field=models.CharField(choices=PAY_STATES, default="untracked", max_length=10),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="purchase",
            name="pay_state",
            field=models.CharField(choices=PAY_STATES, default="unpaid", max_length=10),
        ),
        migrations.AddConstraint(
            model_name="purchase",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("bill_total__isnull", True),
                    models.Q(("bill_total__gte", 0), ("bill_total__lt", 100000000)),
                    _connector="OR",
                ),
                name="stk_purchase_bill_range",
            ),
        ),
        migrations.AddConstraint(
            model_name="purchase",
            constraint=models.CheckConstraint(
                condition=models.Q(("pay_state__in", ["untracked", "unpaid", "partial", "paid"])),
                name="stk_purchase_pay_state",
            ),
        ),
        # ---- supplier payments ---------------------------------------------------------------
        migrations.CreateModel(
            name="PurchasePayment",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("paid_on", models.DateField()),
                (
                    "method",
                    models.CharField(
                        choices=[
                            ("cash", "Cash"),
                            ("bank_transfer", "Bank transfer"),
                            ("card", "Card"),
                            ("cheque", "Cheque"),
                            ("other", "Other"),
                        ],
                        max_length=16,
                    ),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=12)),
                ("reference", models.CharField(blank=True, max_length=80)),
                ("entry_key", models.UUIDField(unique=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("voided_at", models.DateTimeField(blank=True, null=True)),
                ("void_reason", models.CharField(blank=True, max_length=300)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "purchase",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payments",
                        to="stock.purchase",
                    ),
                ),
                (
                    "voided_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["paid_on", "id"],
                "indexes": [
                    models.Index(fields=["purchase", "paid_on", "id"], name="stk_ppay_purchase")
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0), ("amount__lt", 100000000)),
                        name="stk_ppay_amount_range",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("method__in", ["cash", "bank_transfer", "card", "cheque", "other"])
                        ),
                        name="stk_ppay_method",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("voided_at__isnull", True), ("voided_by__isnull", True)),
                            models.Q(("voided_at__isnull", False), ("voided_by__isnull", False)),
                            _connector="OR",
                        ),
                        name="stk_ppay_void_pair",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("voided_at__isnull", True),
                            ("void_reason__regex", "\\S"),
                            _connector="OR",
                        ),
                        name="stk_ppay_void_reason",
                    ),
                ],
            },
        ),
        migrations.RunSQL(GUARDS_SQL, GUARDS_SQL_REVERSE),
    ]
