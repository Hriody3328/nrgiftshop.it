from django.db import migrations

# L9: this migration writes no rows (it only replaces a function and adds triggers), and the
# previous one altered the tables; they are separate transactions on purpose.
CREATE = """
-- (1) the invariant also covers reservations: reserved = sum(qty) of the ACTIVE reservations.
-- The check re-reads everything; it never trusts NEW.* values.
CREATE OR REPLACE FUNCTION stock_check_variant(v bigint) RETURNS void AS $$
DECLARE
    oh integer; dm integer; rs integer; lots bigint; dls bigint; res bigint;
BEGIN
    SELECT on_hand, damaged, reserved INTO oh, dm, rs FROM stock_variantstock WHERE variant_id = v;
    IF NOT FOUND THEN oh := 0; dm := 0; rs := 0; END IF;
    SELECT COALESCE(SUM(qty_left), 0) INTO lots FROM stock_stocklot WHERE variant_id = v;
    SELECT COALESCE(SUM(qty_left), 0) INTO dls FROM stock_damagedlot WHERE variant_id = v;
    SELECT COALESCE(SUM(qty), 0) INTO res FROM stock_stockreservation
        WHERE variant_id = v AND status = 'active';
    IF oh <> lots OR dm <> dls OR rs <> res THEN
        RAISE EXCEPTION 'stock invariant broken for variant %: on_hand % vs lots %, damaged % vs damaged lots %, reserved % vs active reservations %',
            v, oh, lots, dm, dls, rs, res
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER stock_stockreservation_invariant
    AFTER INSERT OR UPDATE OR DELETE ON stock_stockreservation
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION stock_invariant_trigger();

-- (2) reservations: never deleted; only the status moves, once: active -> released | consumed
CREATE TRIGGER stock_stockreservation_no_delete BEFORE DELETE ON stock_stockreservation
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();

CREATE FUNCTION stock_stockreservation_guard() RETURNS trigger AS $$
BEGIN
    IF NEW.order_line_id IS DISTINCT FROM OLD.order_line_id
       OR NEW.variant_id IS DISTINCT FROM OLD.variant_id
       OR NEW.qty IS DISTINCT FROM OLD.qty
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'stock_stockreservation: order line, variant, qty and created_at are fixed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status
       AND NOT (OLD.status = 'active' AND NEW.status IN ('released', 'consumed')) THEN
        RAISE EXCEPTION 'stock_stockreservation: status can only move from active to released or consumed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_stockreservation_guard BEFORE UPDATE ON stock_stockreservation
    FOR EACH ROW EXECUTE FUNCTION stock_stockreservation_guard();

-- (3) FIFO parts of a line: never deleted; only returned_qty may change, and only upward
CREATE TRIGGER stock_orderlinelot_no_delete BEFORE DELETE ON stock_orderlinelot
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();

CREATE FUNCTION stock_orderlinelot_guard() RETURNS trigger AS $$
BEGIN
    IF NEW.order_line_id IS DISTINCT FROM OLD.order_line_id
       OR NEW.lot_id IS DISTINCT FROM OLD.lot_id
       OR NEW.qty IS DISTINCT FROM OLD.qty
       OR NEW.unit_cost IS DISTINCT FROM OLD.unit_cost
       OR NEW.returned_qty < OLD.returned_qty THEN
        RAISE EXCEPTION 'stock_orderlinelot: only returned_qty may change, and only upward'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_orderlinelot_guard BEFORE UPDATE ON stock_orderlinelot
    FOR EACH ROW EXECUTE FUNCTION stock_orderlinelot_guard();
"""

# Reverse restores the plan-004 function (0002) and drops the new triggers.
DROP = """
DROP TRIGGER IF EXISTS stock_orderlinelot_guard ON stock_orderlinelot;
DROP FUNCTION IF EXISTS stock_orderlinelot_guard();
DROP TRIGGER IF EXISTS stock_orderlinelot_no_delete ON stock_orderlinelot;
DROP TRIGGER IF EXISTS stock_stockreservation_guard ON stock_stockreservation;
DROP FUNCTION IF EXISTS stock_stockreservation_guard();
DROP TRIGGER IF EXISTS stock_stockreservation_no_delete ON stock_stockreservation;
DROP TRIGGER IF EXISTS stock_stockreservation_invariant ON stock_stockreservation;
CREATE OR REPLACE FUNCTION stock_check_variant(v bigint) RETURNS void AS $$
DECLARE
    oh integer; dm integer; lots bigint; dls bigint;
BEGIN
    SELECT on_hand, damaged INTO oh, dm FROM stock_variantstock WHERE variant_id = v;
    IF NOT FOUND THEN oh := 0; dm := 0; END IF;
    SELECT COALESCE(SUM(qty_left), 0) INTO lots FROM stock_stocklot WHERE variant_id = v;
    SELECT COALESCE(SUM(qty_left), 0) INTO dls FROM stock_damagedlot WHERE variant_id = v;
    IF oh <> lots OR dm <> dls THEN
        RAISE EXCEPTION 'stock invariant broken for variant %: on_hand % vs lots %, damaged % vs damaged lots %',
            v, oh, lots, dm, dls
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):
    dependencies = [("stock", "0004_order_line_reservations")]

    operations = [migrations.RunSQL(sql=CREATE, reverse_sql=DROP)]
