"""T11: the transition table is the only way a status changes (pure, no database)."""

import itertools

import pytest

from apps.orders import transitions
from apps.orders.errors import TransitionRefused
from apps.orders.models import OrderStatus

STATUSES = [s.value for s in OrderStatus]
ROLES = ["customer", "staff", "owner", "system"]
CHANNELS = ["online", "store"]

# Written out by hand (not derived from TABLE): who may do what, online orders only.
ALLOWED = {
    ("new", "confirmed", "system"),
    ("new", "confirmed", "staff"),
    ("new", "confirmed", "owner"),
    ("new", "rejected", "staff"),
    ("new", "rejected", "owner"),
    ("new", "expired", "system"),
    ("new", "cancelling", "staff"),
    ("new", "cancelling", "owner"),
    ("confirmed", "cancelling", "staff"),
    ("confirmed", "cancelling", "owner"),
    ("confirmed", "shipped", "staff"),
    ("confirmed", "shipped", "owner"),
    ("confirmed", "ready_for_pickup", "staff"),
    ("confirmed", "ready_for_pickup", "owner"),
    ("shipped", "delivered", "staff"),
    ("shipped", "delivered", "owner"),
    ("ready_for_pickup", "delivered", "staff"),
    ("ready_for_pickup", "delivered", "owner"),
    ("shipped", "delivery_refused", "staff"),
    ("shipped", "delivery_refused", "owner"),
    ("ready_for_pickup", "delivery_refused", "staff"),
    ("ready_for_pickup", "delivery_refused", "owner"),
    ("cancelling", "cancelled", "system"),
    ("cancelling", "new", "owner"),
    ("cancelling", "confirmed", "owner"),
}

# plan-012: set by the system when a return is finished, online orders and counter sales
RETURNS = {
    ("delivered", "partially_returned", "system"),
    ("delivered", "returned", "system"),
    ("partially_returned", "returned", "system"),
}

# plan-024: how a held PayPal counter sale ends (store orders)
HELD = {
    ("new", "delivered", "system"),
    ("new", "delivered", "staff"),
    ("new", "delivered", "owner"),
    ("new", "expired", "system"),
    ("new", "cancelling", "staff"),
    ("new", "cancelling", "owner"),
    ("cancelling", "cancelled", "system"),
}

CASES = list(itertools.product(STATUSES, STATUSES, ROLES, CHANNELS))


@pytest.mark.parametrize(("src", "dst", "role", "channel"), CASES)
def test_t11_every_triple_not_in_the_table_is_refused(src, dst, role, channel):
    table = ALLOWED if channel == "online" else HELD
    if (src, dst, role) in table | RETURNS:
        assert transitions.assert_transition(src, dst, role, channel).to_status == dst
    else:
        with pytest.raises(TransitionRefused):
            transitions.assert_transition(src, dst, role, channel)


def test_table_has_exactly_the_written_out_rows():
    rows = {(r.from_status, r.to_status, a) for r in transitions.TABLE for a in r.actors}
    assert rows == ALLOWED | HELD | RETURNS
    pairs = {(a, b) for a, b, _ in ALLOWED}
    held = {(a, b) for a, b, _ in HELD}
    returns = {(a, b) for a, b, _ in RETURNS}
    for r in transitions.TABLE:
        key = (r.from_status, r.to_status)
        online = {"online"} if key in pairs | returns else set()
        store = {"store"} if key in held | returns else set()
        assert r.channels == online | store, key


def test_final_statuses_have_no_way_out():
    finals = {"rejected", "expired", "cancelled", "delivery_refused", "returned"}
    assert not [r for r in transitions.TABLE if r.from_status in finals]
    # a delivered order leaves that status only through a return
    out = {r.to_status for r in transitions.TABLE if r.from_status == "delivered"}
    assert out == {"returned", "partially_returned"}


def test_a_customer_has_no_status_change():
    assert not [r for r in transitions.TABLE if "customer" in r.actors]
