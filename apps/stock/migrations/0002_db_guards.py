from django.db import migrations

CREATE = """
-- (1) the movement ledger is append-only
CREATE FUNCTION stock_stockmovement_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'stock_stockmovement is append-only (% not allowed)', TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_stockmovement_no_update_delete
    BEFORE UPDATE OR DELETE ON stock_stockmovement
    FOR EACH ROW EXECUTE FUNCTION stock_stockmovement_append_only();

-- (2) + (6) history is never deleted
CREATE FUNCTION stock_no_delete() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows are never deleted', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_stocklot_no_delete BEFORE DELETE ON stock_stocklot
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();
CREATE TRIGGER stock_damagedlot_no_delete BEFORE DELETE ON stock_damagedlot
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();
CREATE TRIGGER stock_purchase_no_delete BEFORE DELETE ON stock_purchase
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();
CREATE TRIGGER stock_purchaseline_no_delete BEFORE DELETE ON stock_purchaseline
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();
CREATE TRIGGER stock_suppliercredit_no_delete BEFORE DELETE ON stock_suppliercredit
    FOR EACH ROW EXECUTE FUNCTION stock_no_delete();

-- (4) immutable columns
CREATE FUNCTION stock_stocklot_immutable() RETURNS trigger AS $$
BEGIN
    IF NEW.variant_id IS DISTINCT FROM OLD.variant_id
       OR NEW.source IS DISTINCT FROM OLD.source
       OR NEW.purchase_line_id IS DISTINCT FROM OLD.purchase_line_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'stock_stocklot: variant, source, purchase line and created_at are fixed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_stocklot_immutable BEFORE UPDATE ON stock_stocklot
    FOR EACH ROW EXECUTE FUNCTION stock_stocklot_immutable();

CREATE FUNCTION stock_damagedlot_immutable() RETURNS trigger AS $$
BEGIN
    IF NEW.variant_id IS DISTINCT FROM OLD.variant_id
       OR NEW.lot_id IS DISTINCT FROM OLD.lot_id
       OR NEW.source IS DISTINCT FROM OLD.source
       OR NEW.unit_cost IS DISTINCT FROM OLD.unit_cost
       OR NEW.cost_includes_vat IS DISTINCT FROM OLD.cost_includes_vat THEN
        RAISE EXCEPTION 'stock_damagedlot: variant, lot, source and cost are fixed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER stock_damagedlot_immutable BEFORE UPDATE ON stock_damagedlot
    FOR EACH ROW EXECUTE FUNCTION stock_damagedlot_immutable();

-- (3) + (5) invariant: on_hand = sum(lot.qty_left), damaged = sum(damaged lot.qty_left).
-- The check re-reads everything; it never trusts NEW.* values. A missing counter row counts as 0.
CREATE FUNCTION stock_check_variant(v bigint) RETURNS void AS $$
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

CREATE FUNCTION stock_invariant_trigger() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM stock_check_variant(OLD.variant_id);
    ELSE
        PERFORM stock_check_variant(NEW.variant_id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER stock_stocklot_invariant
    AFTER INSERT OR UPDATE ON stock_stocklot
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION stock_invariant_trigger();
CREATE CONSTRAINT TRIGGER stock_damagedlot_invariant
    AFTER INSERT OR UPDATE ON stock_damagedlot
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION stock_invariant_trigger();
CREATE CONSTRAINT TRIGGER stock_variantstock_invariant
    AFTER INSERT OR UPDATE OR DELETE ON stock_variantstock
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION stock_invariant_trigger();
"""

DROP = """
DROP TRIGGER IF EXISTS stock_variantstock_invariant ON stock_variantstock;
DROP TRIGGER IF EXISTS stock_damagedlot_invariant ON stock_damagedlot;
DROP TRIGGER IF EXISTS stock_stocklot_invariant ON stock_stocklot;
DROP FUNCTION IF EXISTS stock_invariant_trigger();
DROP FUNCTION IF EXISTS stock_check_variant(bigint);
DROP TRIGGER IF EXISTS stock_damagedlot_immutable ON stock_damagedlot;
DROP FUNCTION IF EXISTS stock_damagedlot_immutable();
DROP TRIGGER IF EXISTS stock_stocklot_immutable ON stock_stocklot;
DROP FUNCTION IF EXISTS stock_stocklot_immutable();
DROP TRIGGER IF EXISTS stock_suppliercredit_no_delete ON stock_suppliercredit;
DROP TRIGGER IF EXISTS stock_purchaseline_no_delete ON stock_purchaseline;
DROP TRIGGER IF EXISTS stock_purchase_no_delete ON stock_purchase;
DROP TRIGGER IF EXISTS stock_damagedlot_no_delete ON stock_damagedlot;
DROP TRIGGER IF EXISTS stock_stocklot_no_delete ON stock_stocklot;
DROP FUNCTION IF EXISTS stock_no_delete();
DROP TRIGGER IF EXISTS stock_stockmovement_no_update_delete ON stock_stockmovement;
DROP FUNCTION IF EXISTS stock_stockmovement_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("stock", "0001_initial")]

    operations = [migrations.RunSQL(sql=CREATE, reverse_sql=DROP)]
