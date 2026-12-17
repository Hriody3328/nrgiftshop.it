"""`customer_rows` / `customer_card` (plan-008 F19, T57)."""

from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import CustomerProfile
from apps.orders import customer_list_selectors as sel
from apps.orders.models import Order, Payment
from apps.orders.tests.conftest import category, make_product, shop_ready, variant  # noqa: F401
from apps.orders.tests.svc import make_customer, place, stock_up

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def stocked(owner, variant):  # noqa: F811
    stock_up(owner, variant, 60)
    return variant


def order_for(user, stocked, owner, *, status="new", paid=None, key="k"):
    order = place(
        (stocked, 1),
        option="A",
        delivery="pickup",
        user=user,
        key=key,
        ip=f"ip-{key}",
        session=f"s-{key}",
    ).order
    Order.objects.filter(pk=order.pk).update(status=status)
    if paid:
        Payment.objects.create(
            order=order, kind="payment", method="cash", amount=paid, recorded_by=owner
        )
    return Order.objects.get(pk=order.pk)


def rows(q="", level=""):
    return sel.with_money(list(sel.customer_rows(q, level)))


def test_levels_and_filters():
    guest = make_customer(registered=False)
    reg = make_customer()
    ver = make_customer(verified=True)
    by_id = {r.user_id: r for r in rows()}
    assert by_id[guest.pk].level == "guest"
    assert by_id[reg.pk].level == "registered"
    assert by_id[ver.pk].level == "verified" and by_id[ver.pk].verified
    assert {r.user_id for r in rows(level="guest")} == {guest.pk}
    assert {r.user_id for r in rows(level="registered")} == {reg.pk}
    assert {r.user_id for r in rows(level="verified")} == {ver.pk}
    assert len(rows(level="nonsense")) == 3


def test_a_flagged_customer_with_an_incomplete_profile_is_listed_as_verified():
    user = make_customer(registered=False)
    CustomerProfile.objects.update_or_create(user=user, defaults={})
    from apps.accounts.actors import SYSTEM
    from apps.accounts.services import grant_verified

    grant_verified(user, "owner", actor=SYSTEM)
    assert [r.level for r in rows() if r.user_id == user.pk] == ["verified"]


def test_search_by_name_email_and_phone():
    a = make_customer()
    b = make_customer()
    a.full_name = "Giulia Bianchi"
    a.save(update_fields=["full_name"])
    CustomerProfile.objects.filter(user=b).update(phone="+39 399 7654321")
    assert {r.user_id for r in rows("giulia")} == {a.pk}
    assert {r.user_id for r in rows(b.email.upper())} == {b.pk}
    assert {r.user_id for r in rows("7654321")} == {b.pk}
    assert rows("nobody-here") == []


def test_only_active_looking_customers_not_erased_or_staff(owner, staff):
    erased = make_customer()
    erased.is_active = False
    erased.erased_at = timezone.now()
    erased.save(update_fields=["is_active", "erased_at"])
    inactive = make_customer()
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    ids = {r.user_id for r in rows()}
    assert erased.pk not in ids and owner.pk not in ids and staff.pk not in ids
    assert inactive.pk in ids
    assert sel.customer_card(erased.pk) is None
    assert sel.customer_card(staff.pk) is None
    assert sel.customer_card(0) is None


def test_counts_paid_and_open_balance(stocked, owner):
    user = make_customer()
    other = make_customer()
    delivered = order_for(user, stocked, owner, status="delivered", paid=None, key="a")
    Payment.objects.create(
        order=delivered, kind="payment", method="cash", amount=delivered.total, recorded_by=owner
    )
    open_one = order_for(user, stocked, owner, status="confirmed", paid=D("1.00"), key="b")
    order_for(user, stocked, owner, status="cancelled", paid=D("2.00"), key="c")
    order_for(other, stocked, owner, key="d")
    row = next(r for r in rows() if r.user_id == user.pk)
    assert row.orders == 3
    assert row.paid == delivered.total
    assert row.open_balance == open_one.total - D("1.00")
    assert next(r for r in rows() if r.user_id == other.pk).paid == D("0.00")


def test_constant_queries(stocked, owner, django_assert_num_queries):
    for i in range(6):
        order_for(make_customer(), stocked, owner, key=f"q{i}")
    with django_assert_num_queries(2):
        sel.with_money(list(sel.customer_rows()))


def test_card_history_and_reasons(owner):
    from apps.orders.services.verified import owner_grant_verified, owner_revoke_verified

    user = make_customer()
    owner_grant_verified(user.pk, actor=owner, reason="secret one")
    owner_revoke_verified(user.pk, actor=owner, reason="secret two")
    hidden = sel.customer_card(user.pk)
    assert hidden is not None and [h.reason for h in hidden.history] == ["", ""]
    assert [h.granted for h in hidden.history] == [False, True]
    shown = sel.customer_card(user.pk, with_reasons=True)
    assert shown is not None
    assert [h.reason for h in shown.history] == ["secret two", "secret one"]
    assert shown.history[0].actor == owner.email


def test_card_query_count(owner, django_assert_num_queries):
    user = make_customer(verified=True)
    with django_assert_num_queries(3):
        sel.customer_card(user.pk, with_reasons=True)


def test_a_partially_returned_order_shows_no_open_balance(stocked, owner):
    user = make_customer()
    order = order_for(user, stocked, owner, status="partially_returned", paid=D("1.00"), key="pr")
    assert order.total > D("1.00")
    row = next(r for r in rows() if r.user_id == user.pk)
    assert row.open_balance == D("0.00")
    assert row.paid == D("1.00")


def test_verified_with_an_incomplete_profile_is_flagged_incomplete():
    user = make_customer(registered=False)
    CustomerProfile.objects.update_or_create(user=user, defaults={})
    from apps.accounts.actors import SYSTEM
    from apps.accounts.services import grant_verified

    grant_verified(user, "owner", actor=SYSTEM)
    full = make_customer(verified=True)
    by_id = {r.user_id: r for r in rows(level="verified")}
    assert by_id[user.pk].verified and not by_id[user.pk].complete
    assert by_id[full.pk].verified and by_id[full.pk].complete
