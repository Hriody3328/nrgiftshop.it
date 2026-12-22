"""plan-021 fix round 1: the DB ties each return line to its stock movements, a purchase with a
live return cannot be voided, and the return movements point at their return line only. Only
function bodies and one CHECK change (no rows are written); the reverse puts the 0011 bodies and
the 0011 CHECK back.
"""

import django.db.models.expressions
from django.conf import settings
from django.db import migrations, models

GUARDS_SQL = r"""
CREATE OR REPLACE FUNCTION stock_check_purchase_return(rid bigint) RETURNS void AS $$
DECLARE
    r stock_purchasereturn%ROWTYPE;
    h stock_supplierpayment%ROWTYPE;
    n integer;
    ln stock_purchasereturnline%ROWTYPE;
    taken bigint; back bigint; voids bigint; strays bigint;
BEGIN
    SELECT * INTO r FROM stock_purchasereturn WHERE id = rid;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT count(*) INTO n FROM stock_supplierpayment WHERE purchase_return_id = rid;
    IF n <> 1 THEN
        RAISE EXCEPTION 'purchase return %: % credit headers (exactly one needed)', rid, n
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT * INTO h FROM stock_supplierpayment WHERE purchase_return_id = rid;
    IF h.origin <> 'return' OR h.method <> 'return_credit'
       OR h.supplier_id IS DISTINCT FROM r.supplier_id
       OR h.amount IS DISTINCT FROM r.credit_total
       OR h.paid_on IS DISTINCT FROM r.date
       OR h.reference IS DISTINCT FROM r.number
       OR (h.voided_at IS NULL) <> (r.voided_at IS NULL) THEN
        RAISE EXCEPTION 'purchase return %: its credit header does not match', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM stock_purchasereturnline WHERE purchase_return_id = rid) THEN
        RAISE EXCEPTION 'purchase return %: no lines', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    -- every line is tied to its stock movements: the units left the lot (supplier_return, -qty,
    -- same lot and variant) and, when the return is voided, came back (return_void, +qty); a live
    -- return has no return_void movement
    FOR ln IN SELECT * FROM stock_purchasereturnline WHERE purchase_return_id = rid LOOP
        SELECT COALESCE(SUM(on_hand_delta) FILTER (WHERE kind = 'supplier_return'), 0),
               COALESCE(SUM(on_hand_delta) FILTER (WHERE kind = 'return_void'), 0),
               count(*) FILTER (WHERE kind = 'return_void'),
               count(*) FILTER (WHERE lot_id IS DISTINCT FROM ln.lot_id
                                   OR variant_id IS DISTINCT FROM ln.variant_id)
            INTO taken, back, voids, strays
            FROM stock_stockmovement WHERE purchase_return_line_id = ln.id;
        IF taken <> -ln.qty OR strays > 0
           OR (r.voided_at IS NULL AND voids > 0)
           OR (r.voided_at IS NOT NULL AND back <> ln.qty) THEN
            RAISE EXCEPTION 'purchase return %: line % does not match its stock movements', rid, ln.id
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END LOOP;
END;
$$ LANGUAGE plpgsql;
-- a movement of a return line re-runs the return check at COMMIT (the line may have been inserted
-- earlier, and the movement is what ties it to the stock)
CREATE FUNCTION stock_stockmovement_return_invariant() RETURNS trigger AS $$
DECLARE
    rid bigint;
BEGIN
    SELECT purchase_return_id INTO rid FROM stock_purchasereturnline
        WHERE id = NEW.purchase_return_line_id;
    IF rid IS NOT NULL THEN
        PERFORM stock_check_purchase_return(rid);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER stock_stockmovement_return_invariant
    AFTER INSERT ON stock_stockmovement
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (NEW.purchase_return_line_id IS NOT NULL)
    EXECUTE FUNCTION stock_stockmovement_return_invariant();

CREATE OR REPLACE FUNCTION stock_purchase_alloc_guard() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM stock_purchasepayment
        WHERE purchase_id = OLD.id AND supplier_payment_id IS NOT NULL AND voided_at IS NULL
    ) THEN
        RAISE EXCEPTION 'a purchase with a live supplier payment allocation cannot change supplier or be voided'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.supplier_id IS NOT NULL AND OLD.supplier_id IS DISTINCT FROM NEW.supplier_id AND EXISTS (
        SELECT 1 FROM stock_purchaseline pl
        JOIN stock_stocklot lt ON lt.purchase_line_id = pl.id
        JOIN stock_purchasereturnline rl ON rl.lot_id = lt.id
        JOIN stock_purchasereturn r ON r.id = rl.purchase_return_id
        WHERE pl.purchase_id = OLD.id AND r.voided_at IS NULL
    ) THEN
        RAISE EXCEPTION 'a purchase with a live purchase return cannot change supplier'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.voided_at IS NULL AND NEW.voided_at IS NOT NULL AND EXISTS (
        SELECT 1 FROM stock_purchaseline pl
        JOIN stock_stocklot lt ON lt.purchase_line_id = pl.id
        JOIN stock_purchasereturnline rl ON rl.lot_id = lt.id
        JOIN stock_purchasereturn r ON r.id = rl.purchase_return_id
        WHERE pl.purchase_id = OLD.id AND r.voided_at IS NULL
    ) THEN
        RAISE EXCEPTION 'a purchase with a live purchase return cannot be voided'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
GUARDS_SQL_REVERSE = r"""
DROP TRIGGER IF EXISTS stock_stockmovement_return_invariant ON stock_stockmovement;
DROP FUNCTION IF EXISTS stock_stockmovement_return_invariant();

CREATE OR REPLACE FUNCTION stock_check_purchase_return(rid bigint) RETURNS void AS $$
DECLARE
    r stock_purchasereturn%ROWTYPE;
    h stock_supplierpayment%ROWTYPE;
    n integer;
BEGIN
    SELECT * INTO r FROM stock_purchasereturn WHERE id = rid;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT count(*) INTO n FROM stock_supplierpayment WHERE purchase_return_id = rid;
    IF n <> 1 THEN
        RAISE EXCEPTION 'purchase return %: % credit headers (exactly one needed)', rid, n
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT * INTO h FROM stock_supplierpayment WHERE purchase_return_id = rid;
    IF h.origin <> 'return' OR h.method <> 'return_credit'
       OR h.supplier_id IS DISTINCT FROM r.supplier_id
       OR h.amount IS DISTINCT FROM r.credit_total
       OR h.paid_on IS DISTINCT FROM r.date
       OR h.reference IS DISTINCT FROM r.number
       OR (h.voided_at IS NULL) <> (r.voided_at IS NULL) THEN
        RAISE EXCEPTION 'purchase return %: its credit header does not match', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM stock_purchasereturnline WHERE purchase_return_id = rid) THEN
        RAISE EXCEPTION 'purchase return %: no lines', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION stock_purchase_alloc_guard() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM stock_purchasepayment
        WHERE purchase_id = OLD.id AND supplier_payment_id IS NOT NULL AND voided_at IS NULL
    ) THEN
        RAISE EXCEPTION 'a purchase with a live supplier payment allocation cannot change supplier or be voided'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.supplier_id IS NOT NULL AND OLD.supplier_id IS DISTINCT FROM NEW.supplier_id AND EXISTS (
        SELECT 1 FROM stock_purchaseline pl
        JOIN stock_stocklot lt ON lt.purchase_line_id = pl.id
        JOIN stock_purchasereturnline rl ON rl.lot_id = lt.id
        JOIN stock_purchasereturn r ON r.id = rl.purchase_return_id
        WHERE pl.purchase_id = OLD.id AND r.voided_at IS NULL
    ) THEN
        RAISE EXCEPTION 'a purchase with a live purchase return cannot change supplier'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

_OTHER = (
    ("damaged_lot__isnull", True),
    ("order_line__isnull", True),
    ("purchase_line__isnull", True),
)


def _shape_condition(*, tight: bool) -> models.Q:
    """The 0011 stk_move_shape (tight=False) or the 0012 one (tight=True): the two return shapes
    also have no purchase line, damaged lot or order line, and return_void no supplier credit."""
    extra = _OTHER if tight else ()
    void_credit = (("supplier_credit__isnull", True),) if tight else ()
    return models.Q(
        models.Q(
            ("kind", "purchase_in"),
            ("damaged_delta", 0),
            ("on_hand_delta__gt", 0),
            ("lot__isnull", False),
            ("purchase_line__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "purchase_fix"),
            models.Q(("on_hand_delta", 0), _negated=True),
            ("damaged_delta", 0),
            ("lot__isnull", False),
            ("purchase_line__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "adjust_in"),
            ("damaged_delta", 0),
            ("on_hand_delta__gt", 0),
            ("lot__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "adjust_out"),
            ("damaged_delta", 0),
            ("on_hand_delta__lt", 0),
            ("lot__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "damaged_in"),
            (
                "damaged_delta",
                django.db.models.expressions.CombinedExpression(
                    models.F("on_hand_delta"), "*", models.Value(-1)
                ),
            ),
            ("on_hand_delta__lt", 0),
            ("lot__isnull", False),
            ("damaged_lot__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "write_off"),
            ("damaged_delta__lt", 0),
            ("on_hand_delta", 0),
            ("damaged_lot__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "repair_in"),
            ("damaged_delta__lt", 0),
            (
                "on_hand_delta",
                django.db.models.expressions.CombinedExpression(
                    models.F("damaged_delta"), "*", models.Value(-1)
                ),
            ),
            ("lot__isnull", False),
            ("damaged_lot__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "sale_out"),
            ("damaged_delta", 0),
            ("on_hand_delta__lt", 0),
            ("lot__isnull", False),
            ("order_line__isnull", False),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "supplier_return"),
            ("supplier_credit__isnull", False),
            models.Q(
                models.Q(
                    ("damaged_delta", 0),
                    ("on_hand_delta__lt", 0),
                    ("lot__isnull", False),
                ),
                models.Q(
                    ("damaged_delta__lt", 0),
                    ("on_hand_delta", 0),
                    ("damaged_lot__isnull", False),
                ),
                _connector="OR",
            ),
            ("purchase_return_line__isnull", True),
        ),
        models.Q(
            ("kind", "supplier_return"),
            ("damaged_delta", 0),
            ("on_hand_delta__lt", 0),
            ("supplier_credit__isnull", True),
            ("lot__isnull", False),
            ("purchase_return_line__isnull", False),
            *extra,
        ),
        models.Q(
            ("kind", "return_void"),
            ("damaged_delta", 0),
            ("on_hand_delta__gt", 0),
            *void_credit,
            ("lot__isnull", False),
            ("purchase_return_line__isnull", False),
            *extra,
        ),
        _connector="OR",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("catalogue", "0002_wishlistitem"),
        ("orders", "0008_coupon_guards"),
        ("stock", "0011_purchase_return"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="stockmovement", name="stk_move_shape"),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.CheckConstraint(
                condition=_shape_condition(tight=True), name="stk_move_shape"
            ),
        ),
        migrations.RunSQL(GUARDS_SQL, GUARDS_SQL_REVERSE),
    ]
