"""plan-007: the My orders index, and two changes to the `orders_order_frozen()` guard.

- The contact `email` may change only to the GDPR erasure placeholder `erased-<id>@erased.invalid`,
  and only on a finished order with an unchanged status (NULL guards: a final order's email can
  never be blanked, and a store order, whose email is NULL, never gets a placeholder).
- `user_id` may go NULL -> X (a guest order is linked to an account) but never X -> Y.

Reverse restores the exact 0003 body. plan-011 must build its coupon guards on top of this body.
"""

from django.db import migrations

# The 0003 body (`0003_more_guards.py`), used by the reverse.
OLD_BODY = """
CREATE OR REPLACE FUNCTION orders_order_frozen() RETURNS trigger AS $$
BEGIN
    IF NEW.number IS DISTINCT FROM OLD.number
       OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.subtotal IS DISTINCT FROM OLD.subtotal
       OR NEW.savings IS DISTINCT FROM OLD.savings
       OR NEW.coupon_discount IS DISTINCT FROM OLD.coupon_discount
       OR NEW.shipping_fee IS DISTINCT FROM OLD.shipping_fee
       OR NEW.total IS DISTINCT FROM OLD.total
       OR NEW.deposit_amount IS DISTINCT FROM OLD.deposit_amount
       OR NEW.delivery_method IS DISTINCT FROM OLD.delivery_method
       OR NEW.email IS DISTINCT FROM OLD.email THEN
        RAISE EXCEPTION 'orders_order: number, channel, contact email, delivery method and the money columns are frozen'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.payment_option IS DISTINCT FROM OLD.payment_option
       AND NOT (OLD.payment_option IN ('A', 'B') AND NEW.payment_option = 'C'
                AND OLD.status = 'new' AND NEW.status = 'new') THEN
        RAISE EXCEPTION 'orders_order: payment_option can only change from A or B to C on a new order'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

# A raw string, so that `\.` reaches SQL unchanged.
NEW_BODY = r"""
CREATE OR REPLACE FUNCTION orders_order_frozen() RETURNS trigger AS $$
BEGIN
    IF NEW.number IS DISTINCT FROM OLD.number
       OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.subtotal IS DISTINCT FROM OLD.subtotal
       OR NEW.savings IS DISTINCT FROM OLD.savings
       OR NEW.coupon_discount IS DISTINCT FROM OLD.coupon_discount
       OR NEW.shipping_fee IS DISTINCT FROM OLD.shipping_fee
       OR NEW.total IS DISTINCT FROM OLD.total
       OR NEW.deposit_amount IS DISTINCT FROM OLD.deposit_amount
       OR NEW.delivery_method IS DISTINCT FROM OLD.delivery_method THEN
        RAISE EXCEPTION 'orders_order: number, channel, contact email, delivery method and the money columns are frozen'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.email IS DISTINCT FROM OLD.email
       AND NOT (OLD.status IN ('delivered','cancelled','expired','rejected',
                               'delivery_refused','returned','partially_returned')
                AND NEW.status = OLD.status
                AND OLD.email IS NOT NULL
                AND NEW.email IS NOT NULL
                AND NEW.email ~ '^erased-[0-9]+@erased\.invalid$') THEN
        RAISE EXCEPTION 'orders_order: the contact email is frozen (GDPR erasure placeholder only)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.user_id IS NOT NULL AND NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'orders_order: a linked order never moves to another account'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.payment_option IS DISTINCT FROM OLD.payment_option
       AND NOT (OLD.payment_option IN ('A', 'B') AND NEW.payment_option = 'C'
                AND OLD.status = 'new' AND NEW.status = 'new') THEN
        RAISE EXCEPTION 'orders_order: payment_option can only change from A or B to C on a new order'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

# Written as SQL (not an `Index` on the model): `models.py` is not part of this work package.
INDEX_UP = """
CREATE INDEX ord_user_created ON orders_order (user_id, created_at DESC)
    WHERE user_id IS NOT NULL;
"""
INDEX_DOWN = "DROP INDEX IF EXISTS ord_user_created;"


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0005_cart"),
    ]

    operations = [
        migrations.RunSQL(sql=INDEX_UP, reverse_sql=INDEX_DOWN),
        migrations.RunSQL(sql=NEW_BODY, reverse_sql=OLD_BODY),
    ]
