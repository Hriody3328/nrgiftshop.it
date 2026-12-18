"""plan-011 C1: coupon guards on `orders_order`.

- `orders_order_frozen()` also freezes `coupon_code` (built on the live 0006 body, every other
  rule unchanged).
- CHECK `ord_coupon_needs_code`: a discount always comes with the code that earned it. Every
  existing order has `coupon_discount = 0`, so it passes without a backfill.

Reverse restores the 0006 body literally and drops the CHECK.
"""

from importlib import import_module

from django.db import migrations, models

# A raw string, so that `\.` reaches SQL unchanged.
NEW_BODY = r"""
CREATE OR REPLACE FUNCTION orders_order_frozen() RETURNS trigger AS $$
BEGIN
    IF NEW.number IS DISTINCT FROM OLD.number
       OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.subtotal IS DISTINCT FROM OLD.subtotal
       OR NEW.savings IS DISTINCT FROM OLD.savings
       OR NEW.coupon_code IS DISTINCT FROM OLD.coupon_code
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

# The 0006 body, restored literally by the reverse.
OLD_BODY = import_module("apps.orders.migrations.0006_customer_accounts").NEW_BODY


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0007_portal_ops"),
    ]

    operations = [
        migrations.RunSQL(sql=NEW_BODY, reverse_sql=OLD_BODY),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(
                condition=models.Q(coupon_discount=0) | ~models.Q(coupon_code=""),
                name="ord_coupon_needs_code",
            ),
        ),
    ]
