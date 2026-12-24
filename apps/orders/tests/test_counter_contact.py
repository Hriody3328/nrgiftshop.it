"""plan-022 WP7: the optional quick contact of a counter sale, stored at INSERT; a linked
account overrides it; it never enters the quote; privacy reaches a typed email."""

from decimal import Decimal
from unittest import mock

import pytest
from allauth.account.models import EmailAddress
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import User
from apps.accounts.privacy import Subject
from apps.orders.errors import ValidationFailed
from apps.orders.models import Order
from apps.orders.pricing import CustomerRef, QuoteItem
from apps.orders.privacy import OrdersSection, subject_orders
from apps.orders.services import access, counter
from apps.orders.services.counter import CounterContact, CounterPayment, create_counter_sale
from apps.orders.services.linking import link_guest_orders
from apps.orders.tests.svc import make_customer, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 30)
    return variant


def sell(stocked, staff, **kw):
    return create_counter_sale(
        [QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=staff, **kw
    )


def test_contact_is_stored_cleaned_at_insert(stocked, staff):
    order = sell(
        stocked,
        staff,
        contact=CounterContact("  Anna   Verdi ", " 333 1 ", "  Anna@Example.TEST "),
    )
    order.refresh_from_db()
    assert (order.name, order.phone, order.email) == ("Anna Verdi", "333 1", "anna@example.test")


def test_no_contact_leaves_name_blank_and_email_null(stocked, staff):
    order = sell(stocked, staff)
    assert (order.name, order.phone, order.email) == ("", "", None)
    order = sell(stocked, staff, contact=CounterContact())
    assert order.email is None


@pytest.mark.parametrize(
    "contact,field",
    [
        (CounterContact(email="nope"), "email"),
        (CounterContact(email="a@b"), "email"),
        (CounterContact(name="x" * 151), "name"),
        (CounterContact(phone="1" * 31), "phone"),
    ],
)
def test_bad_contact_is_refused_and_writes_nothing(stocked, staff, contact, field):
    with pytest.raises(ValidationFailed) as err:
        sell(stocked, staff, contact=contact)
    assert field in err.value.errors
    assert not Order.objects.exists()


def test_a_linked_customer_overrides_the_typed_values(stocked, owner):
    buyer = make_customer()
    order = sell(
        stocked,
        owner,
        customer=buyer,
        contact=CounterContact("Typed", "999", "typed@example.test"),
    )
    assert order.user_id == buyer.pk
    assert (order.name, order.phone, order.email) == ("Maria Rossi", "+39 333 1234567", buyer.email)


def test_a_typed_email_never_enters_the_quote_customer(stocked, staff):
    seen = []
    real = counter.counter_quote

    def spy(lines, **kw):
        seen.append(kw.get("customer"))
        return real(lines, **kw)

    with mock.patch.object(counter, "counter_quote", spy):
        sell(stocked, staff, contact=CounterContact(email="anna@example.test"))
    assert seen == [None]
    assert not hasattr(CustomerRef(), "contact")


def test_a_typed_email_takes_the_placement_advisory_lock(stocked, staff):
    with mock.patch.object(counter, "lock_placement_keys") as lock:
        sell(stocked, staff, contact=CounterContact(email="Anna@Example.test"))
        lock.assert_called_once_with(emails=["anna@example.test"])
        lock.reset_mock()
        sell(stocked, staff)
        sell(stocked, staff, contact=CounterContact(name="Only name"))
        lock.assert_not_called()


def test_a_typed_email_lock_is_a_real_pg_advisory_lock(stocked, staff):
    with CaptureQueriesContext(connection) as ctx:
        sell(stocked, staff, contact=CounterContact(email="anna@example.test"))
    assert any("pg_advisory_xact_lock" in q["sql"] for q in ctx.captured_queries)


def _subject(email):
    return Subject(user_id=make_customer().pk, emails=frozenset({email}))


def test_privacy_subject_reaches_a_store_order_with_a_typed_email_only(stocked, staff):
    typed = sell(stocked, staff, contact=CounterContact("Anna", "333", "anna@example.test"))
    sell(stocked, staff)  # a walk-in: no email, never found
    sell(stocked, staff, contact=CounterContact(email="other@example.test"))
    s = _subject("anna@example.test")
    assert list(subject_orders(s).values_list("pk", flat=True)) == [typed.pk]
    exported = OrdersSection().export(s)
    assert len(exported["orders"]) == 1
    row = exported["orders"][0]
    # a typed email is never verified: only the number, date, total and items are shown (LOW-1)
    assert set(row) == {"number", "created_at", "total", "lines"}
    assert row["number"] == typed.number and set(row["lines"][0]) >= {"product", "qty"}
    assert "Anna" not in str(exported) and "333" not in str(exported)
    assert OrdersSection().blockers(s) == []


def test_a_linked_store_order_keeps_the_full_export_and_its_blockers(stocked, owner):
    buyer = make_customer()
    order = sell(stocked, owner, customer=buyer)
    s = Subject(user_id=buyer.pk, emails=frozenset({buyer.email}))
    row = OrdersSection().export(s)["orders"][0]
    assert row["number"] == order.number
    assert row["name"] == "Maria Rossi" and row["email"] == buyer.email and "payments" in row
    assert "return_window" in OrdersSection().blockers(s)


@pytest.mark.parametrize("who", ["staff", "owner"])
def test_a_staff_or_owner_email_is_not_a_customer_email(stocked, staff, owner, who):
    account = {"staff": staff, "owner": owner}[who]
    with pytest.raises(ValidationFailed) as err:
        sell(stocked, staff, contact=CounterContact(email=account.email.upper()))
    assert "email" in err.value.errors
    assert not Order.objects.exists()


def test_a_typed_counter_email_never_auto_links_to_a_later_account(stocked, staff):
    order = sell(stocked, staff, contact=CounterContact(email="late@example.test"))
    user = User.objects.create_user("late@example.test", "pw-Str0ng!pass", role="customer")
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    link_guest_orders(user)
    order.refresh_from_db()
    assert order.user_id is None


def test_resend_link_refuses_a_store_order_with_an_email(stocked, staff):
    order = sell(stocked, staff, contact=CounterContact(email="anna@example.test"))
    assert access.resend_link(order.number, "anna@example.test") is None
    with pytest.raises(ValueError):
        access.rotate_token(order.pk)
    order.refresh_from_db()
    assert not order.access_token_hash
    assert Decimal(order.total) > 0
