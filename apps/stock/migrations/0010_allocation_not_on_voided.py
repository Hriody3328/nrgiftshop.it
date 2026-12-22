"""plan-020 review 4: an allocation is never inserted on a voided purchase (0009 guards the other
direction: a purchase holding a live allocation cannot be voided). The insert guard of 0008 is
replaced in place (same function, the trigger keeps pointing at it).

Like 0008, reversing refuses while supplier payments exist. Each migration runs in its own
transaction, so without this refusal `migrate stock 0007` would commit the reverse of 0010 and 0009
(dropping the guards) before 0008 refuses."""

from django.db import migrations

_HEAD = """
CREATE OR REPLACE FUNCTION stock_purchasepayment_allocation_guard() RETURNS trigger AS $$
DECLARE
    h stock_supplierpayment%ROWTYPE;
    buyer bigint;
    dead timestamptz;
BEGIN
    IF NEW.supplier_payment_id IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT * INTO h FROM stock_supplierpayment WHERE id = NEW.supplier_payment_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'allocation without a supplier payment header'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.paid_on IS DISTINCT FROM h.paid_on
       OR NEW.method IS DISTINCT FROM h.method
       OR NEW.reference IS DISTINCT FROM h.reference THEN
        RAISE EXCEPTION 'an allocation must have the date, type and reference of its supplier payment'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT supplier_id, voided_at INTO buyer, dead FROM stock_purchase WHERE id = NEW.purchase_id;
    IF buyer IS DISTINCT FROM h.supplier_id THEN
        RAISE EXCEPTION 'an allocation must be on a purchase of the supplier of its payment'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
"""
_VOIDED_CHECK = """
    IF dead IS NOT NULL THEN
        RAISE EXCEPTION 'an allocation cannot be put on a voided purchase'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
"""
_TAIL = """
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

SQL = _HEAD + _VOIDED_CHECK + _TAIL
REVERSE = _HEAD + _TAIL  # the 0008 body (the unused `dead` variable is harmless)


def _forward(apps, schema_editor):
    """Nothing to do: the reverse guard below is the point of this operation."""


def _refuse_if_money(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT EXISTS (SELECT 1 FROM stock_supplierpayment)")
        if cur.fetchone()[0]:
            raise RuntimeError(
                "Cannot reverse 0010: stock_supplierpayment holds supplier payments"
                " (the DB guards of 0008-0010 must stay)"
            )


class Migration(migrations.Migration):
    dependencies = [("stock", "0009_purchase_alloc_guard")]

    operations = [
        migrations.RunSQL(SQL, REVERSE),
        # last here = first on reverse: refuse before any guard is changed or dropped
        migrations.RunPython(_forward, _refuse_if_money),
    ]
