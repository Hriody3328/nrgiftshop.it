"""T06: `available_actions` matrix, plus a service cross-check (shown => the service accepts,
hidden => it refuses) on ~20 real orders."""

from dataclasses import replace
from decimal import Decimal
from unittest import mock

import pytest
from django.db import transaction
from django.utils import timezone

from apps.orders import actions as A
from apps.orders import hooks
from apps.orders.errors import OrderError
from apps.orders.models import Order
from apps.orders.pin import pin_for
from apps.orders.selectors import balance, cancel_request_is_open
from apps.orders.services import ledger, lifecycle
from apps.orders.services.cancel_request import decline_cancellation
from apps.orders.tests.factories import make_payment

D = Decimal


def state(**kw) -> A.ActionState:
    base = {
        "status": "new", "channel": "online", "option": "C", "method": "pickup",
        "needs_review": False, "paid": D("0"), "balance": D("50"), "in_flight": False,
        "role": "staff", "request_open": False, "pin_blocked": False, "expired": False,
        "deposit_in": False,
    }  # fmt: skip
    base.update(kw)
    return A.ActionState(**base)


def acts(**kw) -> frozenset[str]:
    return A.available_actions(state(**kw))


# --- the pure matrix ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kw", "shown", "hidden"),
    [
        # confirm / reject
        ({}, {"confirm", "reject", "cancel"}, {"ship", "pay", "deliver", "collect"}),
        ({"expired": True}, {"reject"}, {"confirm"}),
        ({"needs_review": True}, {"cancel"}, {"confirm", "reject"}),
        ({"paid": D("5")}, {"confirm"}, {"reject", "cancel"}),
        ({"in_flight": True}, {"confirm"}, {"reject", "cancel"}),
        ({"option": "B"}, {"cancel"}, {"confirm", "reject"}),
        ({"option": "B", "deposit_in": True, "paid": D("20")}, {"confirm"}, {"reject", "cancel"}),
        ({"option": "A"}, {"cancel"}, {"confirm", "reject"}),
        # Manual confirm off: no Confirm, no Switch to pay-later; Reject / Cancel stay
        ({"manual_confirm": False}, {"reject", "cancel"}, {"confirm"}),
        (
            {"option": "B", "deposit_in": True, "paid": D("20"), "manual_confirm": False},
            set(),
            {"confirm"},
        ),
        # ship / ready / pay on Confirmed; collect never on Confirmed
        (
            {"status": "confirmed", "method": "express"},
            {"ship", "pay"},
            {"ready", "collect", "deliver"},
        ),
        ({"status": "confirmed", "method": "standard"}, {"ship", "pay"}, {"ready", "collect"}),
        ({"status": "confirmed"}, {"ready", "pay"}, {"ship", "collect", "deliver"}),
        ({"status": "confirmed", "needs_review": True}, {"pay"}, {"ship", "ready"}),
        ({"status": "confirmed", "in_flight": True}, {"ready"}, {"pay", "cancel"}),
        ({"status": "confirmed", "balance": D("0"), "paid": D("50")}, {"ready"}, {"pay", "cancel"}),
        # shipped / ready
        (
            {"status": "shipped", "method": "express"},
            {"collect", "pay", "refuse"},
            {"deliver", "ship"},
        ),
        ({"status": "shipped", "balance": D("0")}, {"deliver", "refuse"}, {"collect", "pay"}),
        ({"status": "shipped", "in_flight": True}, set(), {"collect", "pay", "refuse"}),
        (
            {"status": "ready_for_pickup", "pin_blocked": True},
            {"pay", "refuse"},
            {"deliver", "collect"},
        ),
        ({"status": "shipped", "needs_review": True}, {"pay", "refuse"}, {"deliver", "collect"}),
        # retrack
        ({"status": "shipped", "has_live_shipment": True}, {"retrack"}, set()),
        ({"status": "confirmed", "has_live_shipment": True}, set(), {"retrack"}),
        ({"status": "shipped", "method": "standard"}, {"retrack"}, set()),  # no live shipment
        ({"status": "shipped", "method": "express"}, set(), {"retrack"}),
        ({"status": "shipped"}, set(), {"retrack"}),
        # cancel requests
        (
            {"status": "confirmed", "request_open": True},
            {"approve_cancel", "decline_cancel", "cancel"},
            set(),
        ),
        (
            {"status": "confirmed", "request_open": True, "paid": D("9")},
            {"decline_cancel"},
            {"approve_cancel", "cancel"},
        ),
        (
            {"status": "confirmed", "request_open": True, "in_flight": True},
            {"decline_cancel"},
            {"approve_cancel", "cancel"},
        ),
        ({"status": "shipped", "request_open": True}, set(), {"approve_cancel", "decline_cancel"}),
        # nothing on final / cancelling for staff
        ({"status": "delivered", "balance": D("0")}, set(), set(A.ALL_ACTIONS)),
        ({"status": "cancelling"}, set(), set(A.ALL_ACTIONS)),
    ],
)
def test_t06_staff_matrix(kw, shown, hidden):
    got = acts(**kw)
    assert shown <= got, f"missing {shown - got}"
    assert not hidden & got, f"unexpected {hidden & got}"
    assert not got & A.OWNER_ONLY_ACTIONS  # staff never get an owner row


def test_t06_owner_rows():
    assert {"cancel"} <= acts(role="owner", paid=D("5"), status="confirmed")
    # switch_to_c: New A / B, D1 holds, nothing in flight
    sw = {"option": "B", "pay_later_delivery_ok": True, "role": "owner"}
    assert "switch_to_c" in acts(**sw)
    assert "switch_to_c" not in acts(**{**sw, "pay_later_delivery_ok": False})  # D1 fails
    assert "switch_to_c" not in acts(**{**sw, "in_flight": True})
    assert "switch_to_c" not in acts(**{**sw, "status": "confirmed"})
    assert "switch_to_c" not in acts(**{**sw, "option": "C"})
    assert "switch_to_c" not in acts(**{**sw, "role": "staff"})
    assert "reset_pin" in acts(role="owner", status="ready_for_pickup")
    assert "reset_pin" not in acts(role="owner", status="delivered")
    assert "reset_pin" not in acts(role="owner", method="express")
    assert "reset_pin" not in acts(role="staff", status="ready_for_pickup")
    assert "abort_cancel" in acts(role="owner", status="cancelling")
    assert "abort_cancel" not in acts(role="owner", status="cancelling", in_flight=True)
    assert "abort_cancel" not in acts(role="owner", status="cancelling", ledger_since_cancel=True)
    assert "abort_cancel" not in acts(role="staff", status="cancelling")
    assert "remove_verified" in acts(role="owner", customer_verified=True, status="delivered")
    assert "remove_verified" not in acts(role="staff", customer_verified=True)
    assert "remove_verified" not in acts(role="owner")


def test_t06_own_order_hides_guarded_actions_only():
    got = acts(role="owner", status="confirmed", method="express", is_own_order=True)
    assert not got & {"ship", "pay", "confirm", "deliver", "collect", "refuse", "retrack"}
    assert "cancel" in got  # decision: cancel / reject have no own-order guard
    assert "reject" in acts(is_own_order=True)
    assert "switch_to_c" not in acts(
        role="owner", option="A", pay_later_delivery_ok=True, is_own_order=True
    )


def test_t06_store_orders_and_unknown_roles_have_no_action():
    assert acts(channel="store", status="delivered", role="owner", customer_verified=True) == set()
    assert acts(role="customer") == set()
    assert acts(role="") == set()


def test_t06_overpaid_needs_owner_correction():
    over = state(status="shipped", method="express", balance=D("-5"), paid=D("60"))
    assert A.needs_owner_correction(over)
    assert not A.needs_owner_correction(replace(over, balance=D("0")))
    assert not A.needs_owner_correction(replace(over, channel="store"))
    got = A.available_actions(over)
    assert not got & {"pay", "collect", "deliver", "ship", "ready"}
    assert "refuse" not in got  # the service cannot close an overpaid balance
    conf = replace(over, status="confirmed")
    assert not A.available_actions(conf) & {"ship", "ready", "pay"}
    assert not A.available_actions(replace(conf, role="owner")) & {"ship", "ready", "pay"}


def test_t06_warnings_and_owner_confirm():
    s = state(status="confirmed", method="express", request_open=True)
    assert A.warnings(s) == {"cancel_request"}
    assert A.warnings(replace(s, request_open=False)) == frozenset()
    assert A.warnings(replace(s, needs_review=True, status="confirmed")) == frozenset()
    own = state(role="owner", status="confirmed", paid=D("10"))
    assert A.needs_owner_confirm("cancel", own)
    assert A.needs_owner_confirm("approve_cancel", own)
    assert A.needs_owner_confirm("refuse", replace(own, status="shipped"))
    assert not A.needs_owner_confirm("cancel", replace(own, paid=D("0")))
    assert not A.needs_owner_confirm("cancel", replace(own, role="staff"))
    assert not A.needs_owner_confirm("ship", own)
    for key in A.OWNER_ONLY_ACTIONS:
        assert A.needs_owner_confirm(key, replace(own, paid=D("0")))


def test_t06_action_state_builds_from_an_order():
    from apps.orders.selectors import Balance

    order = Order(
        status="new", channel="online", payment_option="B", delivery_method="express",
        deposit_amount=D("20"), email="Me@Example.test", expires_at=timezone.now(),
    )  # fmt: skip
    bal = Balance(total=D("60"), credits=D("0"), paid=D("20"), paypal_net=D("20"))
    viewer = mock.Mock(pk=7, email="me@example.test")
    st = A.action_state(
        order,
        role="staff",
        bal=bal,
        in_flight=False,
        request_open=False,
        manual_confirm=True,
        viewer=viewer,
    )
    assert st.deposit_in and st.expired and st.is_own_order
    assert st.balance == D("40") and st.option == "B" and st.method == "express"
    other = A.action_state(
        order,
        role="staff",
        bal=bal,
        in_flight=False,
        request_open=False,
        manual_confirm=True,
        viewer=mock.Mock(pk=8, email="x@y.z"),
    )
    assert not other.is_own_order


# --- service cross-check ----------------------------------------------------------------------


class _Rollback(Exception):
    pass


def _accepts(call) -> bool:
    try:
        with transaction.atomic():
            call()
            raise _Rollback
    except _Rollback:
        return True
    except OrderError:
        return False


def _calls(order: Order, who, bal) -> dict:
    due = bal.balance if bal.balance > 0 else D("1.00")
    pin = pin_for(order.pk, order.pin_version)
    return {
        "confirm": lambda: (
            lifecycle.confirm_b if order.payment_option == "B" else lifecycle.confirm_c
        )(order.pk, actor=who),
        "reject": lambda: lifecycle.reject(order.pk, actor=who, reason="no"),
        "ship": lambda: lifecycle.ship(order.pk, actor=who),
        "ready": lambda: lifecycle.ready(order.pk, actor=who),
        "deliver": lambda: lifecycle.deliver(order.pk, actor=who, pin=pin),
        "collect": lambda: lifecycle.collect_and_deliver(
            order.pk, actor=who, method="cash", amount=bal.balance, pin=pin
        ),
        "pay": lambda: ledger.record_staff_payment(order.pk, method="cash", amount=due, actor=who),
        "refuse": lambda: lifecycle.refuse_delivery(order.pk, actor=who, reason="no"),
        "cancel": lambda: lifecycle.start_cancel(order.pk, actor=who, reason="no"),
        "switch_to_c": lambda: lifecycle.switch_to_c(order.pk, actor=who, reason="no"),
        "abort_cancel": lambda: lifecycle.abort_cancel(order.pk, actor=who, reason="no"),
        "approve_cancel": lambda: lifecycle.start_cancel(
            order.pk, actor=who, reason="no", from_request=True
        ),
        "decline_cancel": lambda: decline_cancellation(order.pk, actor=who, reason="no"),
        "reset_pin": lambda: lifecycle.reset_pin(order.pk, actor=who, reason="no"),
    }  # retrack is a fulfilment service: orders tests do not import it (see fulfilment tests)


def _hours(n: int):
    return timezone.now() + timezone.timedelta(hours=n)


RDY = "ready_for_pickup"

# name -> (option, delivery, order column updates, ledger rows, in_flight)
SCENARIOS = {
    "new_c": ("C", "pickup", {}, [], False),
    "new_c_expired": ("C", "pickup", {"expires_at": _hours(-1)}, [], False),
    "new_c_paid": ("C", "pickup", {}, ["cash10"], False),
    "new_c_in_flight": ("C", "pickup", {}, [], True),
    "new_c_review": ("C", "pickup", {"needs_review": True}, [], False),
    "new_b_deposit": ("B", "pickup", {}, ["deposit"], False),
    "new_b_nodeposit": ("B", "pickup", {}, [], False),
    "new_b_express": ("B", "express", {}, [], False),
    "new_a": ("A", "pickup", {}, [], False),
    "conf_express": ("C", "express", {"status": "confirmed"}, [], False),
    "conf_pickup": ("C", "pickup", {"status": "confirmed"}, [], False),
    "conf_review": ("C", "express", {"status": "confirmed", "needs_review": True}, [], False),
    "conf_in_flight": ("C", "express", {"status": "confirmed"}, [], True),
    "conf_paid": ("C", "pickup", {"status": "confirmed"}, ["cash10"], False),
    "ship_unpaid": ("C", "express", {"status": "shipped"}, [], False),
    "ship_paid": ("C", "express", {"status": "shipped"}, ["full"], False),
    "ship_in_flight": ("C", "express", {"status": "shipped"}, [], True),
    "ship_overpaid": ("C", "express", {"status": "shipped"}, ["over"], False),
    "ready_pin_blocked": ("C", "pickup", {"status": RDY, "pin_failures": 5}, [], False),
    "ready_unpaid": ("C", "pickup", {"status": RDY}, [], False),
    "ready_review": ("C", "pickup", {"status": RDY, "needs_review": True}, ["full"], False),
    "own_order": ("C", "express", {"status": "confirmed"}, [], False),
}  # fmt: skip

# What the matrix hides as POLICY, although the service would accept: an overpaid order is not
# shipped / readied by the UI (section 2.3 note). Everything else must mirror the service.
POLICY_HIDDEN = {("ship_overpaid", "ship"), ("ship_overpaid", "ready")}


def _build(owner, staff, variant, name: str) -> tuple[Order, bool]:
    from apps.orders.tests.svc import make_customer, place, stock_up
    from apps.shop.models import CapKind, CapZone

    option, delivery, updates, rows, in_flight = SCENARIOS[name]
    stock_up(owner, variant, 20)
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
    CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")
    buyer = make_customer(verified=True)
    email = owner.email if name == "own_order" else "buyer@example.test"
    order = place(
        (variant, 2), option=option, delivery=delivery, user=buyer, cap="50100", email=email
    ).order
    Order.objects.filter(pk=order.pk).update(**updates)
    order.refresh_from_db()
    for row in rows:
        if row == "cash10":
            make_payment(order, amount=D("10.00"))
        elif row == "deposit":
            make_payment(
                order, method="paypal", amount=order.deposit_amount,
                paypal_capture_id="CAPX1", verified_at=timezone.now(),
            )  # fmt: skip
        elif row == "full":
            make_payment(order, amount=order.total)
        elif row == "over":
            make_payment(order, amount=order.total + D("5.00"))
    order.refresh_from_db()
    return order, in_flight


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
@pytest.mark.parametrize("role", ["staff", "owner"])
@pytest.mark.parametrize("name", list(SCENARIOS))
def test_t06_service_cross_check(name, role, owner, staff, variant):
    from apps.orders import rules
    from apps.orders.selectors import settings_snapshot

    order, in_flight = _build(owner, staff, variant, name)
    who = owner if role == "owner" else staff
    bal = balance(order)
    d1_ok = (
        rules.delivery_reason(order.delivery_method, order.addr_cap, settings_snapshot()) is None
    )
    st = A.action_state(
        order, role=role, bal=bal, in_flight=in_flight, request_open=cancel_request_is_open(order),
        manual_confirm=True, viewer=who, pin_blocked=order.pin_failures >= 5,
        pay_later_delivery_ok=d1_ok,
    )  # fmt: skip
    shown = A.available_actions(st)
    patch = mock.patch.object(hooks, "fire_has_payment_in_flight", return_value=in_flight)
    with patch:
        for key, call in _calls(order, who, bal).items():
            if (name, key) in POLICY_HIDDEN:
                assert key not in shown
                continue
            ok = _accepts(call)
            assert ok == (key in shown), f"{name}/{role}: {key} shown={key in shown} accepted={ok}"
