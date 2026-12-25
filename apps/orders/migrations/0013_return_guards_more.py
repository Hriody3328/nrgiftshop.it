"""plan-012 hardening of the return guards of 0012 (functions only, no schema change):

- a PayPal part is linked only to a PayPal refund row with a PayPal refund id (D0006);
- a closed return has no pending or failed part;
- the approval, receipt and end columns (and a part's drop reason and finished_at) are written once.

Reverse puts the 0012 function bodies back.
"""

from django.db import migrations

FORWARD_SQL = r"""
CREATE OR REPLACE FUNCTION orders_customerreturn_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('requested', 'approved') THEN
            RAISE EXCEPTION 'orders_customerreturn: a return starts as requested or approved'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.goods_value IS NOT NULL OR NEW.refund_total IS NOT NULL
           OR NEW.shipping_refund <> 0 OR NEW.adjust_reason <> '' THEN
            RAISE EXCEPTION 'orders_customerreturn: a new return has no money yet'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.number IS DISTINCT FROM OLD.number
       OR NEW.order_id IS DISTINCT FROM OLD.order_id
       OR NEW.origin IS DISTINCT FROM OLD.origin
       OR NEW.reason IS DISTINCT FROM OLD.reason
       OR NEW.entry_key IS DISTINCT FROM OLD.entry_key
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.outside_window IS DISTINCT FROM OLD.outside_window
       OR NEW.non_returnable IS DISTINCT FROM OLD.non_returnable
       OR NEW.exception_reason IS DISTINCT FROM OLD.exception_reason THEN
        RAISE EXCEPTION 'orders_customerreturn: the number, order, origin, reason, key, author and exception fields are frozen'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'requested' AND NEW.status IN ('approved', 'rejected'))
        OR (OLD.status = 'approved' AND NEW.status IN ('received', 'rejected'))
        OR (OLD.status = 'received' AND NEW.status IN ('refunding', 'refunded', 'closed'))
        OR (OLD.status = 'refunding' AND NEW.status IN ('refunded', 'closed'))
    ) THEN
        RAISE EXCEPTION 'orders_customerreturn: status cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.goods_value IS DISTINCT FROM OLD.goods_value
       AND NOT (OLD.goods_value IS NULL AND OLD.status = 'approved' AND NEW.status = 'received') THEN
        RAISE EXCEPTION 'orders_customerreturn: goods_value is set once, when the goods are received'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (NEW.refund_total IS DISTINCT FROM OLD.refund_total
        OR NEW.shipping_refund IS DISTINCT FROM OLD.shipping_refund
        OR NEW.adjust_reason IS DISTINCT FROM OLD.adjust_reason)
       AND NOT (OLD.refund_total IS NULL AND NEW.refund_total IS NOT NULL
                AND OLD.status = 'received'
                AND NEW.status IN ('received', 'refunding', 'refunded')) THEN
        RAISE EXCEPTION 'orders_customerreturn: the refund money is set once, when the refund starts'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.decision_reason IS DISTINCT FROM OLD.decision_reason AND OLD.decision_reason <> '' THEN
        RAISE EXCEPTION 'orders_customerreturn: the decision reason is written once'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    -- notes: the privacy erase may blank them; the staff note is also written by the receive step
    IF NEW.customer_note IS DISTINCT FROM OLD.customer_note AND NEW.customer_note <> '' THEN
        RAISE EXCEPTION 'orders_customerreturn: the customer note can only be erased'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.staff_note IS DISTINCT FROM OLD.staff_note AND NEW.staff_note <> ''
       AND NOT (OLD.status = 'approved' AND NEW.status = 'received') THEN
        RAISE EXCEPTION 'orders_customerreturn: the staff note can only be erased, or written when the goods are received'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    -- audit columns: written once
    IF (OLD.approved_at IS NOT NULL AND NEW.approved_at IS DISTINCT FROM OLD.approved_at)
       OR (OLD.approved_by_id IS NOT NULL AND NEW.approved_by_id IS DISTINCT FROM OLD.approved_by_id)
       OR (OLD.received_at IS NOT NULL AND NEW.received_at IS DISTINCT FROM OLD.received_at)
       OR (OLD.received_by_id IS NOT NULL AND NEW.received_by_id IS DISTINCT FROM OLD.received_by_id)
       OR (OLD.finished_at IS NOT NULL AND NEW.finished_at IS DISTINCT FROM OLD.finished_at)
       OR (OLD.decided_by_id IS NOT NULL AND NEW.decided_by_id IS DISTINCT FROM OLD.decided_by_id) THEN
        RAISE EXCEPTION 'orders_customerreturn: the approval, receipt and end fields are written once'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION orders_returnrefund_guard() RETURNS trigger AS $$
DECLARE
    r RECORD;
    p RECORD;
BEGIN
    SELECT status, order_id INTO r FROM orders_customerreturn WHERE id = NEW.customer_return_id;
    IF TG_OP = 'INSERT' THEN
        IF r.status IS DISTINCT FROM 'received' THEN
            RAISE EXCEPTION 'orders_returnrefund: parts are added only while the return is received'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (NEW.kind = 'paypal') <> (NEW.status = 'pending') OR NEW.status NOT IN ('pending', 'completed') THEN
            RAISE EXCEPTION 'orders_returnrefund: a paypal part starts pending, a manual or credit part completed'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.source_payment_id IS NOT NULL THEN
            SELECT order_id, kind, method INTO p FROM orders_payment WHERE id = NEW.source_payment_id;
            IF p.order_id IS DISTINCT FROM r.order_id OR p.kind IS DISTINCT FROM 'payment'
               OR (NEW.kind = 'paypal') <> (p.method = 'paypal') THEN
                RAISE EXCEPTION 'orders_returnrefund: the source is not a matching payment of this order'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;
        END IF;
    ELSE
        IF NEW.customer_return_id IS DISTINCT FROM OLD.customer_return_id
           OR NEW.kind IS DISTINCT FROM OLD.kind
           OR NEW.source_payment_id IS DISTINCT FROM OLD.source_payment_id
           OR NEW.amount IS DISTINCT FROM OLD.amount
           OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'orders_returnrefund: return, kind, source, amount and created_at are frozen'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
            (OLD.status = 'pending' AND NEW.status IN ('completed', 'failed'))
            OR (OLD.status = 'failed' AND NEW.status IN ('pending', 'completed', 'dropped'))
            OR (OLD.status = 'dropped' AND NEW.status = 'completed')
        ) THEN
            RAISE EXCEPTION 'orders_returnrefund: status cannot move from % to %', OLD.status, NEW.status
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (OLD.refund_payment_id IS NOT NULL AND NEW.refund_payment_id IS DISTINCT FROM OLD.refund_payment_id)
           OR (OLD.credit_id IS NOT NULL AND NEW.credit_id IS DISTINCT FROM OLD.credit_id) THEN
            RAISE EXCEPTION 'orders_returnrefund: the refund row and the credit are set once'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (OLD.drop_reason <> '' AND NEW.drop_reason IS DISTINCT FROM OLD.drop_reason)
           OR (OLD.finished_at IS NOT NULL AND NEW.finished_at IS DISTINCT FROM OLD.finished_at) THEN
            RAISE EXCEPTION 'orders_returnrefund: the drop reason and finished_at are written once'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    IF (NEW.refund_payment_id IS NOT NULL OR NEW.credit_id IS NOT NULL) AND NEW.status <> 'completed' THEN
        RAISE EXCEPTION 'orders_returnrefund: only a completed part has a refund row or a credit'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.refund_payment_id IS NOT NULL THEN
        SELECT order_id, kind, method, paypal_refund_id, related_payment_id INTO p
            FROM orders_payment WHERE id = NEW.refund_payment_id;
        IF p.order_id IS DISTINCT FROM r.order_id OR p.kind IS DISTINCT FROM 'refund'
           OR p.related_payment_id IS DISTINCT FROM NEW.source_payment_id THEN
            RAISE EXCEPTION 'orders_returnrefund: the refund row does not refund the source of this part'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        -- D0006: a PayPal part is paid only by a PayPal refund that PayPal gave an id
        IF NEW.kind = 'paypal' AND (p.method IS DISTINCT FROM 'paypal' OR p.paypal_refund_id IS NULL) THEN
            RAISE EXCEPTION 'orders_returnrefund: a paypal part needs a PayPal refund row'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    IF NEW.credit_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM orders_ordercredit WHERE id = NEW.credit_id AND order_id = r.order_id
    ) THEN
        RAISE EXCEPTION 'orders_returnrefund: the credit belongs to another order'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION orders_check_return(rid bigint) RETURNS void AS $$
DECLARE
    r orders_customerreturn%ROWTYPE;
    unreceived bigint; total numeric; parts bigint; open_parts bigint; done bigint;
BEGIN
    SELECT * INTO r FROM orders_customerreturn WHERE id = rid;
    IF NOT FOUND OR r.status NOT IN ('received', 'refunding', 'refunded', 'closed') THEN
        RETURN;
    END IF;
    SELECT count(*) FILTER (WHERE qty_restock IS NULL), COALESCE(SUM(value), 0)
        INTO unreceived, total FROM orders_customerreturnline WHERE customer_return_id = rid;
    IF unreceived > 0 OR r.goods_value IS DISTINCT FROM total THEN
        RAISE EXCEPTION 'return %: every line must be received and goods_value must equal their values', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT count(*), count(*) FILTER (WHERE status IN ('pending', 'failed')),
           count(*) FILTER (WHERE status = 'completed')
        INTO parts, open_parts, done FROM orders_returnrefund WHERE customer_return_id = rid;
    IF r.status = 'refunding' AND parts = 0 THEN
        RAISE EXCEPTION 'return %: refunding without a refund part', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF r.status = 'closed' AND open_parts > 0 THEN
        RAISE EXCEPTION 'return %: closed with an open refund part', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF r.status = 'refunded' AND (open_parts > 0 OR done = 0) THEN
        RAISE EXCEPTION 'return %: refunded needs a completed part and no open one', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;
"""

REVERSE_SQL = r"""
CREATE OR REPLACE FUNCTION orders_customerreturn_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('requested', 'approved') THEN
            RAISE EXCEPTION 'orders_customerreturn: a return starts as requested or approved'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.goods_value IS NOT NULL OR NEW.refund_total IS NOT NULL
           OR NEW.shipping_refund <> 0 OR NEW.adjust_reason <> '' THEN
            RAISE EXCEPTION 'orders_customerreturn: a new return has no money yet'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.number IS DISTINCT FROM OLD.number
       OR NEW.order_id IS DISTINCT FROM OLD.order_id
       OR NEW.origin IS DISTINCT FROM OLD.origin
       OR NEW.reason IS DISTINCT FROM OLD.reason
       OR NEW.entry_key IS DISTINCT FROM OLD.entry_key
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.outside_window IS DISTINCT FROM OLD.outside_window
       OR NEW.non_returnable IS DISTINCT FROM OLD.non_returnable
       OR NEW.exception_reason IS DISTINCT FROM OLD.exception_reason THEN
        RAISE EXCEPTION 'orders_customerreturn: the number, order, origin, reason, key, author and exception fields are frozen'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'requested' AND NEW.status IN ('approved', 'rejected'))
        OR (OLD.status = 'approved' AND NEW.status IN ('received', 'rejected'))
        OR (OLD.status = 'received' AND NEW.status IN ('refunding', 'refunded', 'closed'))
        OR (OLD.status = 'refunding' AND NEW.status IN ('refunded', 'closed'))
    ) THEN
        RAISE EXCEPTION 'orders_customerreturn: status cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.goods_value IS DISTINCT FROM OLD.goods_value
       AND NOT (OLD.goods_value IS NULL AND OLD.status = 'approved' AND NEW.status = 'received') THEN
        RAISE EXCEPTION 'orders_customerreturn: goods_value is set once, when the goods are received'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (NEW.refund_total IS DISTINCT FROM OLD.refund_total
        OR NEW.shipping_refund IS DISTINCT FROM OLD.shipping_refund
        OR NEW.adjust_reason IS DISTINCT FROM OLD.adjust_reason)
       AND NOT (OLD.refund_total IS NULL AND NEW.refund_total IS NOT NULL
                AND OLD.status = 'received'
                AND NEW.status IN ('received', 'refunding', 'refunded')) THEN
        RAISE EXCEPTION 'orders_customerreturn: the refund money is set once, when the refund starts'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.decision_reason IS DISTINCT FROM OLD.decision_reason AND OLD.decision_reason <> '' THEN
        RAISE EXCEPTION 'orders_customerreturn: the decision reason is written once'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    -- notes: the privacy erase may blank them; the staff note is also written by the receive step
    IF NEW.customer_note IS DISTINCT FROM OLD.customer_note AND NEW.customer_note <> '' THEN
        RAISE EXCEPTION 'orders_customerreturn: the customer note can only be erased'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.staff_note IS DISTINCT FROM OLD.staff_note AND NEW.staff_note <> ''
       AND NOT (OLD.status = 'approved' AND NEW.status = 'received') THEN
        RAISE EXCEPTION 'orders_customerreturn: the staff note can only be erased, or written when the goods are received'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION orders_returnrefund_guard() RETURNS trigger AS $$
DECLARE
    r RECORD;
    p RECORD;
BEGIN
    SELECT status, order_id INTO r FROM orders_customerreturn WHERE id = NEW.customer_return_id;
    IF TG_OP = 'INSERT' THEN
        IF r.status IS DISTINCT FROM 'received' THEN
            RAISE EXCEPTION 'orders_returnrefund: parts are added only while the return is received'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (NEW.kind = 'paypal') <> (NEW.status = 'pending') OR NEW.status NOT IN ('pending', 'completed') THEN
            RAISE EXCEPTION 'orders_returnrefund: a paypal part starts pending, a manual or credit part completed'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.source_payment_id IS NOT NULL THEN
            SELECT order_id, kind, method INTO p FROM orders_payment WHERE id = NEW.source_payment_id;
            IF p.order_id IS DISTINCT FROM r.order_id OR p.kind IS DISTINCT FROM 'payment'
               OR (NEW.kind = 'paypal') <> (p.method = 'paypal') THEN
                RAISE EXCEPTION 'orders_returnrefund: the source is not a matching payment of this order'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;
        END IF;
    ELSE
        IF NEW.customer_return_id IS DISTINCT FROM OLD.customer_return_id
           OR NEW.kind IS DISTINCT FROM OLD.kind
           OR NEW.source_payment_id IS DISTINCT FROM OLD.source_payment_id
           OR NEW.amount IS DISTINCT FROM OLD.amount
           OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'orders_returnrefund: return, kind, source, amount and created_at are frozen'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
            (OLD.status = 'pending' AND NEW.status IN ('completed', 'failed'))
            OR (OLD.status = 'failed' AND NEW.status IN ('pending', 'completed', 'dropped'))
            OR (OLD.status = 'dropped' AND NEW.status = 'completed')
        ) THEN
            RAISE EXCEPTION 'orders_returnrefund: status cannot move from % to %', OLD.status, NEW.status
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (OLD.refund_payment_id IS NOT NULL AND NEW.refund_payment_id IS DISTINCT FROM OLD.refund_payment_id)
           OR (OLD.credit_id IS NOT NULL AND NEW.credit_id IS DISTINCT FROM OLD.credit_id) THEN
            RAISE EXCEPTION 'orders_returnrefund: the refund row and the credit are set once'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    IF (NEW.refund_payment_id IS NOT NULL OR NEW.credit_id IS NOT NULL) AND NEW.status <> 'completed' THEN
        RAISE EXCEPTION 'orders_returnrefund: only a completed part has a refund row or a credit'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.refund_payment_id IS NOT NULL THEN
        SELECT order_id, kind, related_payment_id INTO p FROM orders_payment WHERE id = NEW.refund_payment_id;
        IF p.order_id IS DISTINCT FROM r.order_id OR p.kind IS DISTINCT FROM 'refund'
           OR p.related_payment_id IS DISTINCT FROM NEW.source_payment_id THEN
            RAISE EXCEPTION 'orders_returnrefund: the refund row does not refund the source of this part'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    IF NEW.credit_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM orders_ordercredit WHERE id = NEW.credit_id AND order_id = r.order_id
    ) THEN
        RAISE EXCEPTION 'orders_returnrefund: the credit belongs to another order'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION orders_check_return(rid bigint) RETURNS void AS $$
DECLARE
    r orders_customerreturn%ROWTYPE;
    unreceived bigint; total numeric; parts bigint; open_parts bigint; done bigint;
BEGIN
    SELECT * INTO r FROM orders_customerreturn WHERE id = rid;
    IF NOT FOUND OR r.status NOT IN ('received', 'refunding', 'refunded', 'closed') THEN
        RETURN;
    END IF;
    SELECT count(*) FILTER (WHERE qty_restock IS NULL), COALESCE(SUM(value), 0)
        INTO unreceived, total FROM orders_customerreturnline WHERE customer_return_id = rid;
    IF unreceived > 0 OR r.goods_value IS DISTINCT FROM total THEN
        RAISE EXCEPTION 'return %: every line must be received and goods_value must equal their values', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT count(*), count(*) FILTER (WHERE status IN ('pending', 'failed')),
           count(*) FILTER (WHERE status = 'completed')
        INTO parts, open_parts, done FROM orders_returnrefund WHERE customer_return_id = rid;
    IF r.status = 'refunding' AND parts = 0 THEN
        RAISE EXCEPTION 'return %: refunding without a refund part', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF r.status = 'refunded' AND (open_parts > 0 OR done = 0) THEN
        RAISE EXCEPTION 'return %: refunded needs a completed part and no open one', rid
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):
    dependencies = [("orders", "0012_returns")]

    operations = [migrations.RunSQL(FORWARD_SQL, REVERSE_SQL)]
