"""plan-020: a purchase with a live supplier-payment allocation keeps its supplier and cannot be
voided (the service refuses both; this is the DB guard). Void the allocations first."""

from django.db import migrations

SQL = """
CREATE FUNCTION stock_purchase_alloc_guard() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM stock_purchasepayment
        WHERE purchase_id = OLD.id AND supplier_payment_id IS NOT NULL AND voided_at IS NULL
    ) THEN
        RAISE EXCEPTION 'a purchase with a live supplier payment allocation cannot change supplier or be voided'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_purchase_alloc_guard BEFORE UPDATE ON stock_purchase
    FOR EACH ROW WHEN (
        (OLD.supplier_id IS NOT NULL AND OLD.supplier_id IS DISTINCT FROM NEW.supplier_id)
        OR (OLD.voided_at IS NULL AND NEW.voided_at IS NOT NULL)
    ) EXECUTE FUNCTION stock_purchase_alloc_guard();
"""
REVERSE = """
DROP TRIGGER IF EXISTS stock_purchase_alloc_guard ON stock_purchase;
DROP FUNCTION IF EXISTS stock_purchase_alloc_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("stock", "0008_supplier_payment")]

    operations = [migrations.RunSQL(SQL, REVERSE)]
