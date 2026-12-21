"""plan-018: supplier payments on purchases (rules, services, selectors, DB guards, check, race)."""

import re
import threading
import time
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.actors import SYSTEM
from apps.audit.models import ActivityLog
from apps.stock import checks, rules
from apps.stock.errors import (
    DuplicateEntryError,
    LockedError,
    NothingChangedError,
    PermissionDeniedError,
    ValidationFailed,
)
from apps.stock.models import PayState, Purchase, PurchasePayment, SupplierPayMethod
from apps.stock.selectors import purchases as sel
from apps.stock.services.pay_state import PaymentInput
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchase_payments import add_payment, void_payment
from apps.stock.services.purchases import void_purchase

from .purchase_helpers import edit_kwargs, post_lines, receive, set_created_at, today
from .test_races_core import TIMEOUT, run_threads

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _pay(p, actor, amount, **kw):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("paid_on", today())
    kw.setdefault("method", "cash")
    return add_payment(p.pk, actor=actor, amount=D(amount), **kw)


def _state(p) -> str:
    return Purchase.objects.get(pk=p.pk).pay_state


def _excl_vat(shop_settings):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()


def _next_seq() -> int:
    with connection.cursor() as cur:
        cur.execute("SELECT last_value, is_called FROM stock_purchase_number_seq")
        last, called = cur.fetchone()
    return last + 1 if called else last


# ---- rules -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payable", "paid", "tracked", "expected"),
    [
        ("10", "0", False, "untracked"),
        ("10", "10", False, "untracked"),
        ("10", "10", True, "paid"),
        ("10", "12", True, "paid"),
        ("0", "0", True, "paid"),
        ("10", "4", True, "partial"),
        ("10", "0", True, "unpaid"),
    ],
)
def test_rules_pay_state_order(payable, paid, tracked, expected):
    assert rules.pay_state(D(payable), D(paid), tracked=tracked) == expected


def test_rules_due_and_overpaid_never_negative():
    assert rules.due(D("10"), D("4")) == D("6")
    assert rules.due(D("10"), D("15")) == D("0.00")
    assert rules.overpaid(D("10"), D("15")) == D("5")
    assert rules.overpaid(D("10"), D("4")) == D("0.00")
    assert rules.payable(None, D("7")) == D("7")
    assert rules.payable(D("9"), D("7")) == D("9")


# ---- receive_purchase with payments ------------------------------------------------------------


def test_receive_pays_in_full(staff, variant):
    p = receive(staff, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    assert p.pay_state == PayState.PAID == _state(p)
    (pay,) = p.payments.all()
    assert (pay.amount, pay.paid_on, pay.method, pay.created_by) == (
        D("10.00"),
        p.date,
        "cash",
        staff,
    )


def test_receive_part_payment_is_partial(staff, variant):
    p = receive(staff, (variant, 2, "5.00"), payment=PaymentInput("card", D("3.00"), "ref  1"))
    assert _state(p) == "partial"
    assert p.payments.get().reference == "ref 1"


def test_receive_without_payment_is_unpaid(staff, variant):
    p = receive(staff, (variant, 2, "5.00"), payment=None)
    assert _state(p) == "unpaid" and not p.payments.exists()


def test_receive_free_purchase_paid_in_full_is_paid_without_row(staff, variant):
    p = receive(staff, (variant, 2, "0.00"), payment=PaymentInput("cash"))
    assert _state(p) == "paid" and not p.payments.exists()


def test_receive_amount_above_total_refused_and_burns_no_number(staff, variant):
    before = _next_seq()
    with pytest.raises(ValidationFailed) as e:
        receive(staff, (variant, 2, "5.00"), payment=PaymentInput("cash", D("10.01")))
    assert "pay_amount" in e.value.errors
    assert not Purchase.objects.exists()
    assert _next_seq() == before


def test_receive_zero_amount_refused(staff, variant):
    with pytest.raises(ValidationFailed) as e:
        receive(staff, (variant, 2, "5.00"), payment=PaymentInput("cash", D("0")))
    assert "pay_amount" in e.value.errors
    assert not Purchase.objects.exists()


def test_receive_bad_method_refused(staff, variant):
    with pytest.raises(ValidationFailed) as e:
        receive(staff, (variant, 2, "5.00"), payment=PaymentInput("bitcoin"))
    assert "method" in e.value.errors


def test_receive_excl_vat_needs_bill_total(shop_settings, staff, variant):
    _excl_vat(shop_settings)
    before = _next_seq()
    with pytest.raises(ValidationFailed) as e:
        receive(staff, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    assert "bill_total" in e.value.errors
    assert not Purchase.objects.exists() and _next_seq() == before
    p = receive(staff, (variant, 2, "5.00"), bill_total=D("12.20"), payment=PaymentInput("cash"))
    assert p.bill_total == D("12.20") and p.payments.get().amount == D("12.20")
    assert _state(p) == "paid"


def test_receive_excl_vat_asks_for_the_bill_total_before_the_part_amount(
    shop_settings, staff, variant
):
    """A part with IVA (12.20) is above the lines typed without IVA (10.00): the user is first
    told to type the bill total, not that the part is too high."""
    _excl_vat(shop_settings)
    with pytest.raises(ValidationFailed) as e:
        receive(
            staff,
            (variant, 2, "5.00"),
            expected_rates_include_vat=False,
            payment=PaymentInput("cash", D("12.20")),
        )
    assert set(e.value.errors) == {"bill_total"}


def test_receive_bill_total_overrides_lines(staff, variant):
    p = receive(staff, (variant, 2, "5.00"), bill_total=D("8.00"), payment=PaymentInput("cash"))
    assert p.payments.get().amount == D("8.00")
    over = receive(staff, (variant, 2, "5.00"), bill_total=D("8.00"))
    with pytest.raises(ValidationFailed):  # a part above the bill total, though below the lines
        receive(
            staff, (variant, 2, "5.00"), bill_total=D("8.00"), payment=PaymentInput("cash", D("9"))
        )
    assert _state(over) == "unpaid"


def test_receive_log_has_bill_total_and_payment(staff, variant):
    receive(
        staff,
        (variant, 2, "5.00"),
        bill_total=D("9.00"),
        payment=PaymentInput("cash", D("4"), "SECRET"),
    )
    (row,) = ActivityLog.objects.filter(action="stock.purchase_created")
    assert row.data["bill_total"] == "9.00"
    assert row.data["payment"]["method"] == "cash"
    assert D(row.data["payment"]["amount"]) == D("4")
    assert "SECRET" not in str(row.data)


def test_purchase_numbers_unique_and_increasing(staff, variant):
    a, b, c = (receive(staff, (variant, 1, "1.00")) for _ in range(3))
    pattern = re.compile(r"^ACQ-\d{4}-\d{6,}$")
    nums = [a.number, b.number, c.number]
    assert all(pattern.match(n) for n in nums) and len(set(nums)) == 3
    seq = [int(n.rsplit("-", 1)[1]) for n in nums]
    assert seq == sorted(seq) and seq[1] == seq[0] + 1 and seq[2] == seq[1] + 1


# ---- add_payment -------------------------------------------------------------------------------


def test_add_part_then_rest(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    pay, created = _pay(p, staff, "4.00")
    assert created and _state(p) == "partial" and pay.created_by == staff
    _pay(p, staff, "6.00")
    assert _state(p) == "paid"


def test_add_amount_above_due_refused(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    _pay(p, staff, "4.00")
    with pytest.raises(ValidationFailed) as e:
        _pay(p, staff, "6.01")
    assert "amount" in e.value.errors
    assert _state(p) == "partial"


def test_add_when_nothing_due_is_locked(staff, variant):
    p = receive(staff, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    with pytest.raises(LockedError):
        _pay(p, staff, "1.00")


def test_add_same_key_same_user_replays(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    key = uuid.uuid4()
    first, c1 = _pay(p, staff, "4.00", entry_key=key)
    again, c2 = _pay(p, staff, "4.00", entry_key=key)
    assert (c1, c2) == (True, False) and again.pk == first.pk
    assert p.payments.count() == 1


def test_add_same_key_other_user_is_duplicate(staff, owner, variant):
    p = receive(staff, (variant, 2, "5.00"))
    key = uuid.uuid4()
    _pay(p, staff, "4.00", entry_key=key)
    with pytest.raises(DuplicateEntryError):
        _pay(p, owner, "1.00", entry_key=key)


def test_add_same_key_on_another_purchase_is_duplicate(staff, variant):
    p1 = receive(staff, (variant, 2, "5.00"))
    p2 = receive(staff, (variant, 2, "5.00"))
    key = uuid.uuid4()
    _pay(p1, staff, "1.00", entry_key=key)
    with pytest.raises(DuplicateEntryError):
        _pay(p2, staff, "1.00", entry_key=key)
    assert not p2.payments.exists()


def test_add_staff_on_anothers_purchase_refused(make_user, staff, variant):
    other = make_user("other@example.test", "staff")
    p = receive(staff, (variant, 2, "5.00"))
    with pytest.raises(PermissionDeniedError):
        _pay(p, other, "1.00")


def test_add_staff_after_24h_locked_owner_ok(owner, staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    set_created_at(p, timezone.now() - timedelta(hours=25))
    with pytest.raises(LockedError):
        _pay(p, staff, "1.00")
    _pay(p, owner, "1.00")
    assert _state(p) == "partial"


def test_add_to_voided_purchase_locked(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="mistake")
    with pytest.raises(LockedError):
        _pay(p, owner, "1.00")


def test_add_excl_vat_without_bill_total_locked(shop_settings, owner, variant):
    p = receive(owner, (variant, 2, "5.00"), bill_total=D("10"))
    _excl_vat(shop_settings)
    Purchase.objects.filter(pk=p.pk).update(rates_include_vat=False, bill_total=None)
    with pytest.raises(LockedError):
        _pay(p, owner, "1.00")


def test_add_validation_errors(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    with pytest.raises(ValidationFailed) as e:
        _pay(p, staff, "1", paid_on=today() + timedelta(days=1))
    assert "paid_on" in e.value.errors
    with pytest.raises(ValidationFailed) as e:
        _pay(p, staff, "1", method="bitcoin")
    assert "method" in e.value.errors
    with pytest.raises(ValidationFailed) as e:
        _pay(p, staff, "1", reference="x" * 81)
    assert "reference" in e.value.errors
    with pytest.raises(ValidationFailed):
        _pay(p, staff, "0")
    assert not p.payments.exists()


def test_add_system_actor_refused(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    with pytest.raises(PermissionDeniedError):
        _pay(p, SYSTEM, "1.00")


def test_add_moves_updated_at_and_log_has_no_reference(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    before = Purchase.objects.get(pk=p.pk).updated_at
    _pay(p, staff, "3.00", reference="IBAN-SECRET")
    assert Purchase.objects.get(pk=p.pk).updated_at > before
    (row,) = ActivityLog.objects.filter(action="stock.purchase_payment_added")
    assert row.data["amount"] == "3.00" and "reference" not in row.data
    assert "SECRET" not in str(row.data)


# ---- void_payment ------------------------------------------------------------------------------


def test_void_payment_restores_state(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    a, _ = _pay(p, staff, "4.00")
    b, _ = _pay(p, staff, "6.00")
    assert _state(p) == "paid"
    out, voided = void_payment(p.pk, b.pk, actor=staff, reason="wrong")
    assert voided and out.voided_at and _state(p) == "partial"
    void_payment(p.pk, a.pk, actor=staff, reason="wrong")
    assert _state(p) == "unpaid"
    assert ActivityLog.objects.filter(action="stock.purchase_payment_voided").count() == 2


def test_void_payment_twice_returns_false(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    a, _ = _pay(p, staff, "4.00")
    void_payment(p.pk, a.pk, actor=staff, reason="wrong")
    again, voided = void_payment(p.pk, a.pk, actor=staff, reason="other words")
    assert voided is False and again.void_reason == "wrong"


def test_void_payment_of_another_purchase_not_found(staff, variant):
    p1 = receive(staff, (variant, 2, "5.00"))
    p2 = receive(staff, (variant, 2, "5.00"))
    a, _ = _pay(p1, staff, "4.00")
    with pytest.raises(PurchasePayment.DoesNotExist):
        void_payment(p2.pk, a.pk, actor=staff, reason="wrong")
    assert PurchasePayment.objects.get(pk=a.pk).voided_at is None


def test_void_payment_short_reason_refused(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    a, _ = _pay(p, staff, "4.00")
    for reason in ("", "ab", "  a "):
        with pytest.raises(ValidationFailed) as e:
            void_payment(p.pk, a.pk, actor=staff, reason=reason)
        assert "reason" in e.value.errors


def test_void_payment_window_rules(make_user, owner, staff, variant):
    other = make_user("other@example.test", "staff")
    p = receive(staff, (variant, 2, "5.00"))
    a, _ = _pay(p, staff, "4.00")
    with pytest.raises(PermissionDeniedError):
        void_payment(p.pk, a.pk, actor=other, reason="wrong")
    with pytest.raises(PermissionDeniedError):
        void_payment(p.pk, a.pk, actor=SYSTEM, reason="wrong")
    set_created_at(p, timezone.now() - timedelta(hours=25))
    with pytest.raises(LockedError):
        void_payment(p.pk, a.pk, actor=staff, reason="wrong")
    _, voided = void_payment(p.pk, a.pk, actor=owner, reason="wrong")
    assert voided and _state(p) == "unpaid"


def test_void_payment_moves_updated_at(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    a, _ = _pay(p, staff, "4.00")
    before = Purchase.objects.get(pk=p.pk).updated_at
    void_payment(p.pk, a.pk, actor=staff, reason="wrong")
    assert Purchase.objects.get(pk=p.pk).updated_at > before


# ---- void_purchase -----------------------------------------------------------------------------


def test_void_purchase_voids_payments_and_freezes_state(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    a, _ = _pay(p, owner, "3.00")
    b, _ = _pay(p, owner, "2.00")
    c, _ = _pay(p, owner, "1.00")
    void_payment(p.pk, c.pk, actor=owner, reason="early")
    early = PurchasePayment.objects.get(pk=c.pk).voided_at
    assert _state(p) == "partial"
    out = void_purchase(
        p.pk, actor=owner, loaded_at=Purchase.objects.get(pk=p.pk).updated_at, reason="whole"
    )
    rows = {r.pk: r for r in PurchasePayment.objects.filter(purchase=p)}
    assert rows[a.pk].voided_at == rows[b.pk].voided_at == out.voided_at
    assert rows[a.pk].void_reason == rows[b.pk].void_reason == "whole"
    assert rows[c.pk].voided_at == early and rows[c.pk].void_reason == "early"
    assert _state(p) == "partial"  # frozen, not refreshed
    (row,) = ActivityLog.objects.filter(action="stock.purchase_voided")
    assert row.data["payments"] == 2 and row.data["paid"] == "5.00"


# ---- update_purchase ---------------------------------------------------------------------------


def _edit(p, actor, **over):
    return update_purchase(p.pk, actor=actor, **edit_kwargs(p, **over))


def _lines_with(p, qty=None, cost=None):
    (ln,) = post_lines(p)
    return [LineEdit(ln.line_id, ln.variant_id, qty or ln.qty, cost or ln.unit_cost)]


def test_edit_raising_qty_or_cost_of_paid_purchase_makes_it_partial(owner, variant):
    p = receive(owner, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    _edit(p, owner, lines=_lines_with(p, qty=3))
    assert _state(p) == "partial"
    _pay(p, owner, "5.00")
    assert _state(p) == "paid"
    _edit(p, owner, lines=_lines_with(p, cost=D("6.00")))
    assert _state(p) == "partial"
    assert sel.pay_summary_with_cost([p.pk])[p.pk]["due"] == D("3.00")


def test_edit_lowering_keeps_paid_and_derives_overpaid(owner, variant):
    p = receive(owner, (variant, 4, "5.00"), payment=PaymentInput("cash"))
    _edit(p, owner, lines=_lines_with(p, qty=2))
    assert _state(p) == "paid"
    s = sel.pay_summary_with_cost([p.pk])[p.pk]
    assert (s["over"], s["due"], s["paid"]) == (D("10.00"), D("0.00"), D("20.00"))


def test_edit_sets_and_clears_bill_total(owner, variant):
    p = receive(owner, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    _edit(p, owner, bill_total=D("15.00"))
    p.refresh_from_db()
    assert p.bill_total == D("15.00") and p.pay_state == "partial"
    _edit(p, owner, bill_total=None)
    p.refresh_from_db()
    assert p.bill_total is None and p.pay_state == "paid"


def test_edit_clear_bill_total_on_excl_vat_refused(shop_settings, owner, variant):
    _excl_vat(shop_settings)
    p = receive(owner, (variant, 2, "5.00"), bill_total=D("12.00"))
    with pytest.raises(ValidationFailed) as e:
        _edit(p, owner, bill_total=None)
    assert "bill_total" in e.value.errors
    p.refresh_from_db()
    assert p.bill_total == D("12.00")


def test_edit_bill_total_only_change_is_a_change(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    _edit(p, owner, bill_total=D("11.00"))
    with pytest.raises(NothingChangedError):
        _edit(p, owner, bill_total=D("11.00"))
    with pytest.raises(NothingChangedError):
        _edit(p, owner)  # UNCHANGED default


# ---- untracked ---------------------------------------------------------------------------------


def test_untracked_edit_keeps_state_and_first_payment_tracks(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    Purchase.objects.filter(pk=p.pk).update(pay_state="untracked")
    _edit(p, owner, lines=_lines_with(p, qty=3))
    assert _state(p) == "untracked"
    pay, _ = _pay(p, owner, "4.00")
    assert _state(p) == "partial"
    void_payment(p.pk, pay.pk, actor=owner, reason="wrong")
    assert _state(p) == "unpaid"


def test_untracked_first_payment_in_full_is_paid(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    Purchase.objects.filter(pk=p.pk).update(pay_state="untracked")
    _pay(p, owner, "10.00")
    assert _state(p) == "paid"


# ---- selectors ---------------------------------------------------------------------------------


def _busy_purchase(owner, v1, v2):
    p = receive(owner, (v1, 2, "5.00"), (v2, 3, "2.00"), payment=PaymentInput("cash", D("4")))
    _pay(p, owner, "3.00", method="card", paid_on=today())
    gone, _ = _pay(p, owner, "2.00", method="bank_transfer")
    void_payment(p.pk, gone.pk, actor=owner, reason="wrong")
    return p


def test_pay_summary_does_not_multiply_and_is_two_queries(
    owner, variant, variant2, django_assert_max_num_queries
):
    p = _busy_purchase(owner, variant, variant2)
    with django_assert_max_num_queries(2):
        s = sel.pay_summary_with_cost([p.pk])[p.pk]
    assert s["total"] == D("16.00") and s["payable"] == D("16.00")
    assert s["paid"] == D("7.00") and s["due"] == D("9.00") and s["over"] == D("0.00")
    assert s["methods"] == [  #
        str(SupplierPayMethod.CASH.label),
        str(SupplierPayMethod.CARD.label),
    ]  # first-paid order, voided type left out
    assert sel.pay_summary_with_cost([]) == {}


def test_due_sum_follows_filters_and_skips_voided_and_paid(owner, variant, variant2, supplier):
    a = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk, invoice_ref="AAA")
    b = receive(owner, (variant, 1, "4.00"), payment=PaymentInput("cash", D("1")))
    receive(owner, (variant, 1, "9.00"), payment=PaymentInput("cash"))  # paid
    v = receive(owner, (variant, 1, "7.00"))
    void_purchase(v.pk, actor=owner, loaded_at=v.updated_at, reason="mistake")
    assert sel.due_sum_with_cost() == D("13.00")  # 10 + 3
    assert sel.due_sum_with_cost(supplier_id=supplier.pk) == D("10.00")
    assert sel.due_sum_with_cost(q="AAA") == D("10.00")
    assert sel.due_sum_with_cost(q=b.number) == D("3.00")
    assert a.number != b.number


def test_show_due_and_counts_and_search_by_number(owner, variant):
    unpaid = receive(owner, (variant, 1, "5.00"))
    partial = receive(owner, (variant, 1, "5.00"), payment=PaymentInput("cash", D("1")))
    paid = receive(owner, (variant, 1, "5.00"), payment=PaymentInput("cash"))
    gone = receive(owner, (variant, 1, "5.00"))
    void_purchase(gone.pk, actor=owner, loaded_at=gone.updated_at, reason="mistake")
    kw = {"author_id": owner.pk, "today": today()}
    ids = {r["id"] for r in sel.purchase_list(show="due", **kw)}
    assert ids == {unpaid.pk, partial.pk}
    # `due` and `voided` need neither the author nor the day
    assert {r["id"] for r in sel.purchase_list(show="due")} == {unpaid.pk, partial.pk}
    assert {r["id"] for r in sel.purchase_list(show="voided")} == {gone.pk}
    assert sel.purchase_list(show="month").count() == 4  # no day: the card is ignored
    assert sel.purchase_show_counts(**kw)["due"] == 2
    assert sel.purchase_show_counts(q=unpaid.number, **kw)["due"] == 1
    (row,) = sel.purchase_list(q=paid.number)
    assert row["id"] == paid.pk and row["number"] == paid.number and row["pay_state"] == "paid"
    assert sel.purchase_list(q="ACQ-0000-999999").count() == 0


def test_list_sql_selects_no_money_column(owner, variant):
    p = receive(owner, (variant, 1, "5.00"), payment=PaymentInput("cash"))
    with CaptureQueriesContext(connection) as ctx:
        list(sel.purchase_list(q="x", show="due", author_id=owner.pk, today=today()))
        list(sel.purchase_list())
        sel.purchase_show_counts(q="x", author_id=owner.pk, today=today())
        sel.purchase_detail(p.pk)
    assert ctx.captured_queries
    for q in ctx.captured_queries:
        low = q["sql"].lower()
        assert "unit_cost" not in low and "bill_total" not in low and '"amount"' not in low, q[
            "sql"
        ]


def test_purchase_detail_has_no_bill_total(owner, variant):
    p = receive(owner, (variant, 1, "5.00"), bill_total=D("9.00"))
    d = sel.purchase_detail(p.pk)
    assert "bill_total" not in d and d["number"] == p.number and d["pay_state"] == "unpaid"


def test_payments_selectors(owner, variant, variant2):
    p = _busy_purchase(owner, variant, variant2)
    other = receive(owner, (variant, 1, "1.00"), payment=PaymentInput("cash"))
    rows = list(sel.payments_with_cost(p.pk))
    assert len(rows) == 3 and sum(1 for r in rows if r["voided_at"]) == 1
    one = other.payments.get()
    assert sel.payment_with_cost(p.pk, one.pk) is None
    assert sel.payment_with_cost(other.pk, one.pk)["amount"] == D("1.00")


# ---- DB triggers -------------------------------------------------------------------------------


def _refused(fn):
    with pytest.raises(IntegrityError), transaction.atomic():
        fn()


def test_payment_amount_and_other_columns_cannot_change(owner, variant):
    p = receive(owner, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    pay = p.payments.get()
    _refused(lambda: PurchasePayment.objects.filter(pk=pay.pk).update(amount=D("1.00")))
    _refused(lambda: PurchasePayment.objects.filter(pk=pay.pk).update(reference="changed"))
    _refused(lambda: PurchasePayment.objects.filter(pk=pay.pk).update(method="card"))


def test_payment_cannot_be_deleted(owner, variant):
    p = receive(owner, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    _refused(lambda: PurchasePayment.objects.filter(pk=p.payments.get().pk).delete())


def test_voided_payment_is_frozen_and_void_sets_once(owner, variant):
    p = receive(owner, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    pay = p.payments.get()
    PurchasePayment.objects.filter(pk=pay.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="ok then"
    )  # the void columns may be set once
    _refused(
        lambda: PurchasePayment.objects.filter(pk=pay.pk).update(
            voided_at=None, voided_by=None, void_reason=""
        )
    )
    _refused(lambda: PurchasePayment.objects.filter(pk=pay.pk).update(void_reason="again"))
    _refused(lambda: PurchasePayment.objects.filter(pk=pay.pk).update(voided_at=timezone.now()))


def test_purchase_number_cannot_change(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    _refused(lambda: Purchase.objects.filter(pk=p.pk).update(number="ACQ-2026-999999"))
    p.refresh_from_db()
    assert re.match(r"^ACQ-\d{4}-\d{6,}$", p.number)


# ---- check -------------------------------------------------------------------------------------


def test_check_pay_state_clean_drift_and_voided(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    receive(owner, (variant, 2, "5.00"), payment=PaymentInput("cash"))
    assert checks.check_purchase_pay_state() == []
    Purchase.objects.filter(pk=p.pk).update(pay_state="paid")
    out = checks.check_purchase_pay_state()
    assert len(out) == 1 and f"#{p.pk}" in out[0] and "expected unpaid" in out[0]
    assert not any(ch in out[0] for ch in ("10.00", "5.00"))  # states only, never an amount
    void_purchase(
        p.pk, actor=owner, loaded_at=Purchase.objects.get(pk=p.pk).updated_at, reason="mistake"
    )
    assert checks.check_purchase_pay_state() == []
    assert "check_purchase_pay_state" in {f.__name__ for f in checks.registered_checks()}


# ---- race --------------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_race_two_full_payments_only_one_wins(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    barrier = threading.Barrier(2)

    def go():
        barrier.wait(TIMEOUT)
        return add_payment(
            p.pk,
            actor=staff,
            entry_key=uuid.uuid4(),
            paid_on=today(),
            method="cash",
            amount=D("10.00"),
        )

    results = run_threads(go, go)
    wins = [r for r in results if isinstance(r, tuple)]
    losses = [r for r in results if isinstance(r, (ValidationFailed, LockedError))]
    assert len(wins) == 1 and len(losses) == 1, results
    live = PurchasePayment.objects.filter(purchase=p, voided_at__isnull=True)
    assert sum(r.amount for r in live) == D("10.00")
    assert _state(p) == "paid"


@pytest.mark.django_db(transaction=True)
def test_race_double_tap_that_waited_on_the_lock_gets_the_first_payment(staff, variant):
    """R5: both taps pass the replay check before the lock, then wait on it. The second one must
    find the first payment after the lock, not answer "nothing is due"."""
    p = receive(staff, (variant, 2, "5.00"))
    key = uuid.uuid4()
    held = threading.Event()

    def holder():
        with transaction.atomic():
            Purchase.objects.select_for_update().get(pk=p.pk)
            held.set()
            deadline = time.monotonic() + TIMEOUT - 2
            while time.monotonic() < deadline:  # both taps are queued on the row lock
                with connection.cursor() as cur:
                    # pg_locks is read live (pg_stat_activity is a snapshot inside a transaction)
                    cur.execute("SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted")
                    if cur.fetchone()[0] >= 2:
                        break
                time.sleep(0.02)
            else:
                raise AssertionError("the taps never waited on the lock")
        return "released"

    def tap():
        assert held.wait(TIMEOUT)
        return add_payment(
            p.pk, actor=staff, entry_key=key, paid_on=today(), method="cash", amount=D("10.00")
        )

    released, first, second = run_threads(holder, tap, tap)
    assert released == "released", (released, first, second)
    assert isinstance(first, tuple) and isinstance(second, tuple), (first, second)
    assert {first[1], second[1]} == {True, False}
    assert first[0].pk == second[0].pk
    assert PurchasePayment.objects.filter(purchase=p).count() == 1
    assert _state(p) == "paid"
