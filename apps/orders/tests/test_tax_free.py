"""plan-023: the Tax Free record of a counter sale. Eligibility under the lock (net total, fully
paid, store, delivered), the operator list and "Other", the number rules, one live record per
sale, the transitions and the owner correction, the 7-day staff limit, stale and replay, the DB
trigger, AC4 (nothing else changes), privacy and the ledger-change review."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from apps.accounts.privacy import Subject
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders import hooks
from apps.orders.errors import (
    PermissionDeniedError,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import (
    Order,
    OrderCredit,
    OrderEvent,
    Payment,
    TaxFreeRecord,
)
from apps.orders.privacy import OrdersSection
from apps.orders.services import ledger, tax_free
from apps.orders.tests.factories import make_order, make_payment
from apps.shop.models import ShopSettings
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
_n = iter(range(1, 10_000))


def _sale(total="100.00", paid=True, **kw) -> Order:
    """A delivered counter sale, fully paid in cash (no shipping, no email)."""
    n = next(_n)
    order = make_order(
        **{
            "number": f"NR-2000-{n:06d}",
            "channel": "store",
            "status": "delivered",
            "email": None,
            "delivery_method": None,
            "payment_option": None,
            "subtotal": D(total),
            "shipping_fee": D("0.00"),
            "delivered_at": timezone.now(),
            **kw,
        }
    )
    if paid:
        make_payment(order, amount=order.total)
    return order


def _add(order, actor, number="TF-1001", operator="Global Blue", **kw):
    return tax_free.add_tax_free(order, actor=actor, operator=operator, form_number=number, **kw)


def _state(order, actor, to, expected, **kw):
    return tax_free.set_tax_free_state(
        order, actor=actor, to_state=to, expected_state=expected, **kw
    )


# --- eligibility (R1-1) ----------------------------------------------------------------------
def test_staff_adds_a_record_on_an_eligible_sale(staff):
    order = _sale()
    result = _add(order, staff, number=" tf-1001 ")
    rec = result.record
    assert result.created
    assert (rec.operator, rec.operator_other, rec.form_number) == ("Global Blue", "", "TF-1001")
    assert rec.state == "issued" and rec.created_by_id == staff.pk
    assert rec.validated_at is None and rec.cancelled_at is None


def test_the_minimum_is_inclusive_and_editable(staff):
    with pytest.raises(TransitionRefused):
        _add(_sale("70.00"), staff)
    _add(_sale("70.01"), staff, number="TF-2001")
    ShopSettings.objects.filter(pk=1).update(tax_free_min=D("200.00"))
    with pytest.raises(TransitionRefused):
        _add(_sale("100.00"), staff, number="TF-2002")


def test_online_unpaid_and_undelivered_are_refused(staff):
    online = make_order(subtotal=D("100.00"), status="delivered", delivered_at=timezone.now())
    make_payment(online, amount=online.total)
    with pytest.raises(TransitionRefused):
        _add(online, staff)
    with pytest.raises(TransitionRefused):  # not fully paid
        _add(_sale(paid=False), staff)
    with pytest.raises(TransitionRefused):
        _add(_sale(status="confirmed"), staff)
    assert not TaxFreeRecord.objects.exists()


def test_credits_shrink_the_net_total_and_a_reversal_unpays_it(staff, owner):
    order = _sale("100.00")
    OrderCredit.objects.create(order=order, amount=D("40.00"), reason="x", created_by=owner)
    with pytest.raises(TransitionRefused):  # net 60.00 is below 70.01 (and 40.00 is overpaid)
        _add(order, staff)
    order2 = _sale("100.00")
    pay = order2.payments.get()
    make_payment(order2, kind="reversal", amount=D("100.00"), related_payment=pay)
    with pytest.raises(TransitionRefused):  # nothing paid any more
        _add(order2, staff)


# --- operator and number (R1-6) --------------------------------------------------------------
def test_operator_must_be_listed_or_other(staff):
    with pytest.raises(ValidationFailed) as err:
        _add(_sale(), staff, operator="Nobody")
    assert "operator" in err.value.errors
    with pytest.raises(ValidationFailed) as err:
        _add(_sale(), staff, operator="Other")
    assert "operator_other" in err.value.errors
    rec = _add(_sale(), staff, operator="other", operator_other="  My  Tax Co ").record
    assert (rec.operator, rec.operator_other) == ("Other", "My Tax Co")
    # the case of a listed name is normalised to the Settings spelling
    assert _add(_sale(), staff, number="TF-3001", operator="planet").record.operator == "Planet"
    # operator_other is ignored for a listed operator
    assert _add(_sale(), staff, number="TF-3002", operator_other="zzz").record.operator_other == ""


@pytest.mark.parametrize("bad", ["", "abc", "-ABCD", "AB CD", "AB_CD", "A" * 41, "ÄBCD1"])
def test_bad_numbers_are_field_errors(staff, bad):
    with pytest.raises(ValidationFailed) as err:
        _add(_sale(), staff, number=bad)
    assert "form_number" in err.value.errors


def test_a_number_is_unique_per_operator_ignoring_case(staff):
    _add(_sale(), staff, number="TF-9001")
    with pytest.raises(ValidationFailed) as err:  # another sale, same operator and number
        _add(_sale(), staff, number="tf-9001", operator="global blue")
    assert "form_number" in err.value.errors
    # another operator may use the same number; "Other" names are compared too
    _add(_sale(), staff, number="TF-9001", operator="Planet")
    _add(_sale(), staff, number="TF-9001", operator="Other", operator_other="Acme")
    with pytest.raises(ValidationFailed):
        _add(_sale(), staff, number="TF-9001", operator="Other", operator_other="ACME")
    assert TaxFreeRecord.objects.count() == 3  # nothing leaked from the failed savepoints


def test_a_second_live_record_is_409_and_a_replay_returns_the_first(staff):
    order = _sale()
    first = _add(order, staff).record
    with pytest.raises(TransitionRefused):
        _add(order, staff, number="TF-1002")
    events = OrderEvent.objects.filter(order=order, type="tax_free_added").count()
    replay = _add(order, staff, number="tf-1001")
    assert replay.record.pk == first.pk and not replay.created
    assert OrderEvent.objects.filter(order=order, type="tax_free_added").count() == events == 1


def test_reissue_after_cancel_makes_a_new_record(staff):
    order = _sale()
    first = _add(order, staff).record
    _state(order, staff, "cancelled", "issued", reason="customs_refused")
    with pytest.raises(ValidationFailed):  # the cancelled number stays taken
        _add(order, staff)
    second = _add(order, staff, number="TF-1002", reason_choice="reissued").record
    assert second.pk != first.pk and second.reason_choice == "reissued"
    first.refresh_from_db()
    assert first.state == "cancelled" and first.cancelled_at is not None


# --- transitions (R1-4) ----------------------------------------------------------------------
def test_issued_to_validated_by_staff(staff):
    order = _sale()
    _add(order, staff)
    rec = _state(order, staff, "validated", "issued")
    assert rec.state == "validated" and rec.validated_at and rec.cancelled_at is None


def test_a_final_state_is_corrected_by_the_owner_only_with_a_reason(staff, owner):
    order = _sale()
    _add(order, staff)
    _state(order, staff, "validated", "issued")
    with pytest.raises(PermissionDeniedError):
        _state(order, staff, "cancelled", "validated", reason="other")
    with pytest.raises(ValidationFailed) as err:
        _state(order, owner, "cancelled", "validated")
    assert "reason" in err.value.errors
    with pytest.raises(ValidationFailed):
        _state(order, owner, "cancelled", "validated", reason="free text, not a choice")
    rec = _state(order, owner, "cancelled", "validated", reason="other")
    assert rec.state == "cancelled" and rec.validated_at is None and rec.cancelled_at
    assert rec.reason_choice == "other"
    rec = _state(order, owner, "issued", "cancelled", reason="reissued")
    assert rec.state == "issued" and rec.cancelled_at is None


def test_reopening_a_cancelled_record_is_refused_while_another_is_live(staff, owner):
    order = _sale()
    first = _add(order, staff).record
    _state(order, staff, "cancelled", "issued")
    _add(order, staff, number="TF-1002")
    with pytest.raises(TransitionRefused):
        _state(order, owner, "issued", "cancelled", reason="other", record_id=first.pk)


def test_stale_state_is_409_and_a_double_tap_is_a_success(staff):
    order = _sale()
    _add(order, staff)
    _state(order, staff, "validated", "issued")
    with pytest.raises(StaleOrder):
        _state(order, staff, "cancelled", "issued")  # the page still showed Issued
    again = _state(order, staff, "validated", "validated")
    assert again.state == "validated"
    assert OrderEvent.objects.filter(order=order, type="tax_free_state").count() == 1


def test_no_record_and_a_bad_state(staff):
    with pytest.raises(TransitionRefused):
        _state(_sale(), staff, "validated", "issued")
    order = _sale()
    _add(order, staff)
    with pytest.raises(ValidationFailed):
        _state(order, staff, "frozen", "issued")


# --- the 7-day limit (Q1) --------------------------------------------------------------------
def test_staff_cannot_add_after_seven_days_owner_needs_a_reason(staff, owner):
    order = _sale()
    Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now() - timedelta(days=8))
    with pytest.raises(PermissionDeniedError):
        _add(order, staff)
    with pytest.raises(ValidationFailed) as err:
        _add(order, owner)
    assert "reason_choice" in err.value.errors
    assert _add(order, owner, reason_choice="other").record.state == "issued"


def test_a_sale_inside_the_window_needs_no_reason(staff):
    order = _sale()
    Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now() - timedelta(days=6))
    assert _add(order, staff).created


def test_customers_and_nobody_cannot_act(customer):
    with pytest.raises(PermissionDeniedError):
        _add(_sale(), customer)
    with pytest.raises(PermissionDeniedError):
        _add(_sale(), None)


# --- audit: no personal data, no form number (R1-5) ------------------------------------------
def test_event_and_log_carry_only_record_id_and_state(staff, owner):
    order = _sale()
    rec = _add(order, staff, number="SECRET-77").record
    _state(order, staff, "validated", "issued")
    events = list(OrderEvent.objects.filter(order=order, type__startswith="tax_free"))
    assert [e.type for e in events] == ["tax_free_added", "tax_free_state"]
    assert events[0].data == {"record_id": rec.pk, "state": "issued"}
    assert events[1].data == {"record_id": rec.pk, "state": "validated"}
    logs = list(ActivityLog.objects.filter(action__startswith="order.tax_free"))
    assert {tuple(sorted(entry.data)) for entry in logs} == {("record_id", "state")}
    blob = " ".join(str(e.data) + e.reason for e in events) + " ".join(str(x.data) for x in logs)
    assert "SECRET" not in blob


# --- the DB guards (R1-4) --------------------------------------------------------------------
def _sql(sql, params=()):
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(sql, params)


@pytest.mark.parametrize(
    "column,value",
    [
        ("operator", "Planet"),
        ("operator_other", "x"),
        ("form_number", "TF-0000"),
        ("created_at", "2001-01-01"),
        ("created_by_id", None),
    ],
)
def test_trigger_freezes_the_identity(staff, column, value):
    rec = _add(_sale(), staff).record
    with pytest.raises(IntegrityError):
        _sql(f"UPDATE orders_taxfreerecord SET {column} = %s WHERE id = %s", [value, rec.pk])  # noqa: S608


def test_trigger_freezes_the_order_and_refuses_delete(staff):
    rec = _add(_sale(), staff).record
    other = _sale()
    with pytest.raises(IntegrityError):
        _sql("UPDATE orders_taxfreerecord SET order_id = %s WHERE id = %s", [other.pk, rec.pk])
    with pytest.raises(IntegrityError):
        _sql("DELETE FROM orders_taxfreerecord WHERE id = %s", [rec.pk])
    with pytest.raises(DatabaseError):
        TaxFreeRecord.objects.filter(pk=rec.pk).delete()


def test_checks_refuse_a_wrong_shape(staff):
    rec = _add(_sale(), staff).record
    for sql in (
        "UPDATE orders_taxfreerecord SET state = 'validated' WHERE id = %s",  # no validated_at
        "UPDATE orders_taxfreerecord SET cancelled_at = now() WHERE id = %s",  # still issued
        "UPDATE orders_taxfreerecord SET state = 'bogus' WHERE id = %s",
        "UPDATE orders_taxfreerecord SET reason_choice = 'free text' WHERE id = %s",
    ):
        with pytest.raises(IntegrityError):
            _sql(sql, [rec.pk])


def test_partial_unique_allows_only_one_live_record(staff):
    order = _sale()
    _add(order, staff)
    with pytest.raises(IntegrityError), transaction.atomic():
        TaxFreeRecord.objects.create(order=order, operator="Planet", form_number="TF-5555")


# --- AC4: nothing else changes ---------------------------------------------------------------
def _money_snapshot(order):
    order = Order.objects.get(pk=order.pk)
    cols = ("subtotal", "savings", "coupon_discount", "shipping_fee", "total", "deposit_amount")
    return (
        tuple(getattr(order, c) for c in cols),
        order.status,
        list(Payment.objects.filter(order=order).values_list("id", "kind", "amount")),
        list(OrderCredit.objects.filter(order=order).values_list("id", "amount")),
        list(VariantStock.objects.values_list("variant_id", "on_hand", "reserved")),
    )


def test_ac4_the_record_changes_no_money_credit_payment_or_stock(staff, owner, variant):
    order = _sale()
    before = _money_snapshot(order)
    _add(order, staff)
    _state(order, staff, "validated", "issued")
    _state(order, owner, "cancelled", "validated", reason="other")
    assert _money_snapshot(order) == before


# --- privacy (R1-5) --------------------------------------------------------------------------
def test_export_includes_the_records_of_a_subject_order(staff, customer):
    order = _sale(user=customer, email="buyer@example.test")
    _add(order, staff, number="TF-7001")
    data = OrdersSection().export(
        Subject(user_id=customer.pk, emails=frozenset({"buyer@example.test"}))
    )
    records = data["orders"][0]["tax_free"]
    assert [(r["operator"], r["form_number"], r["state"]) for r in records] == [
        ("Global Blue", "TF-7001", "issued")
    ]


# --- a reversal or a credit after the record (R1-2) ------------------------------------------
def test_a_credit_after_the_record_raises_a_review_and_keeps_the_record(staff, owner):
    order = _sale("100.00")
    rec = _add(order, staff).record
    _state(order, staff, "validated", "issued")
    OrderCredit.objects.create(order=order, amount=D("50.00"), reason="x", created_by=owner)
    hooks.fire_on_ledger_changed(Order.objects.get(pk=order.pk))
    ev = OrderEvent.objects.get(order=order, type="tax_free_review")
    assert ev.data == {"record_id": rec.pk, "state": "validated"}
    assert NotificationOutbox.objects.filter(
        to_user=owner, dedupe_key__startswith="taxfree-review"
    ).exists()
    rec.refresh_from_db()
    assert rec.state == "validated"  # the owner decides, the system never does


def test_a_real_reversal_through_the_ledger_raises_the_review(staff, owner):
    order = _sale("100.00")
    _add(order, staff)
    pay = order.payments.get()
    ledger.reverse_staff_payment(
        pay.pk,
        amount=D("100.00"),
        reason="mistake",
        actor=owner,
        expected_balance=D("0.00"),
        expected_paid=D("100.00"),
        expected_row_left=D("100.00"),
        form_key=uuid.uuid4(),
    )
    assert OrderEvent.objects.filter(order=order, type="tax_free_review").exists()


def test_no_review_while_the_sale_still_qualifies_or_has_no_record(staff):
    order = _sale("100.00")
    hooks.fire_on_ledger_changed(order)  # no record
    _add(order, staff)
    hooks.fire_on_ledger_changed(order)  # still eligible
    assert not OrderEvent.objects.filter(order=order, type="tax_free_review").exists()


# --- the Settings list -----------------------------------------------------------------------
def test_defaults_and_db_checks_on_the_settings_row():
    row = ShopSettings.objects.get(pk=1)
    assert row.tax_free_min == D("70.01") and row.tax_free_operators == ["Global Blue", "Planet"]
    with pytest.raises(IntegrityError), transaction.atomic():
        ShopSettings.objects.filter(pk=1).update(tax_free_min=D("-1"))
    with pytest.raises(IntegrityError), transaction.atomic():
        ShopSettings.objects.filter(pk=1).update(tax_free_operators={"a": 1})
