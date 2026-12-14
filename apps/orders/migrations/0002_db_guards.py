from django.db import migrations

# The structural CHECKs (total formula, total > 0, deposit range, B needs a deposit, the ledger
# shape) and the partial uniques (capture / refund / event / bank reference) are model
# constraints in 0001; this migration adds what a CHECK cannot do (V30).
CREATE = """
-- (1) append-only: ledger, credits, timeline
CREATE FUNCTION orders_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only (% not allowed)', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER orders_payment_append_only BEFORE UPDATE OR DELETE ON orders_payment
    FOR EACH ROW EXECUTE FUNCTION orders_append_only();
CREATE TRIGGER orders_ordercredit_append_only BEFORE UPDATE OR DELETE ON orders_ordercredit
    FOR EACH ROW EXECUTE FUNCTION orders_append_only();
CREATE TRIGGER orders_orderevent_append_only BEFORE UPDATE OR DELETE ON orders_orderevent
    FOR EACH ROW EXECUTE FUNCTION orders_append_only();

-- (2) orders and lines are never deleted
CREATE FUNCTION orders_no_delete() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows are never deleted', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER orders_order_no_delete BEFORE DELETE ON orders_order
    FOR EACH ROW EXECUTE FUNCTION orders_no_delete();
CREATE TRIGGER orders_orderline_no_delete BEFORE DELETE ON orders_orderline
    FOR EACH ROW EXECUTE FUNCTION orders_no_delete();

-- (3) frozen money columns (a correction is an owner credit). INSERT is not affected; status,
-- flags, expires_at, tokens, pin and timestamps stay editable.
CREATE FUNCTION orders_order_frozen() RETURNS trigger AS $$
BEGIN
    IF NEW.number IS DISTINCT FROM OLD.number
       OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.subtotal IS DISTINCT FROM OLD.subtotal
       OR NEW.savings IS DISTINCT FROM OLD.savings
       OR NEW.coupon_discount IS DISTINCT FROM OLD.coupon_discount
       OR NEW.shipping_fee IS DISTINCT FROM OLD.shipping_fee
       OR NEW.total IS DISTINCT FROM OLD.total
       OR NEW.deposit_amount IS DISTINCT FROM OLD.deposit_amount THEN
        RAISE EXCEPTION 'orders_order: number, channel and the money columns are frozen'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER orders_order_frozen BEFORE UPDATE ON orders_order
    FOR EACH ROW EXECUTE FUNCTION orders_order_frozen();

CREATE FUNCTION orders_orderline_frozen() RETURNS trigger AS $$
BEGIN
    IF NEW.order_id IS DISTINCT FROM OLD.order_id
       OR NEW.variant_id IS DISTINCT FROM OLD.variant_id
       OR NEW.qty IS DISTINCT FROM OLD.qty
       OR NEW.list_price IS DISTINCT FROM OLD.list_price
       OR NEW.unit_price IS DISTINCT FROM OLD.unit_price
       OR NEW.coupon_share IS DISTINCT FROM OLD.coupon_share THEN
        RAISE EXCEPTION 'orders_orderline: order, variant, qty, prices and coupon share are frozen'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER orders_orderline_frozen BEFORE UPDATE ON orders_orderline
    FOR EACH ROW EXECUTE FUNCTION orders_orderline_frozen();
"""

DROP = """
DROP TRIGGER IF EXISTS orders_orderline_frozen ON orders_orderline;
DROP FUNCTION IF EXISTS orders_orderline_frozen();
DROP TRIGGER IF EXISTS orders_order_frozen ON orders_order;
DROP FUNCTION IF EXISTS orders_order_frozen();
DROP TRIGGER IF EXISTS orders_orderline_no_delete ON orders_orderline;
DROP TRIGGER IF EXISTS orders_order_no_delete ON orders_order;
DROP FUNCTION IF EXISTS orders_no_delete();
DROP TRIGGER IF EXISTS orders_orderevent_append_only ON orders_orderevent;
DROP TRIGGER IF EXISTS orders_ordercredit_append_only ON orders_ordercredit;
DROP TRIGGER IF EXISTS orders_payment_append_only ON orders_payment;
DROP FUNCTION IF EXISTS orders_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("orders", "0001_initial")]

    operations = [migrations.RunSQL(sql=CREATE, reverse_sql=DROP)]
