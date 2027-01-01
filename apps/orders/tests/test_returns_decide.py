"""plan-012 A3a: the owner approves or rejects a return; the refund suggestion."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.orders import return_selectors
from apps.orders.errors import (
    PermissionDeniedError,
    ReturnNotFound,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import CustomerReturn, CustomerReturnLine, Order, OrderEvent
from apps.orders.services.returns import approve_return, reject_return
from apps.shop.models import ShippingMethod
from apps.stock.models import VariantStock

from .return_helpers import delivered_online, make_return

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def order(owner, staff, variant):
    return delivered_online(owner, staff, variant, qty=2)


@pytest.fixture
def requested(order, staff):
    return make_return(order, staff)[0]


def count(kind):
    return OrderEvent.objects.filter(type=kind).count()


def test_approve_once(requested, owner):
    done = approve_return(requested.pk, actor=owner, expected_status="requested")
    assert done.status == "approved" and done.approved_by_id == owner.pk and done.approved_at
    again = approve_return(requested.pk, actor=owner, expected_status="requested")
    assert again.approved_at == done.approved_at
    assert count("return_approved") == 1


def test_reject_needs_a_reason_and_moves_nothing(requested, owner, order, variant):
    stock = VariantStock.objects.get(variant=variant).on_hand
    with pytest.raises(ValidationFailed) as e:
        reject_return(requested.pk, actor=owner, reason="  ", expected_status="requested")
    assert set(e.value.errors) == {"reason"}
    done = reject_return(requested.pk, actor=owner, reason="too late", expected_status="requested")
    assert (done.status, done.decision_reason, done.decided_by_id) == (
        "rejected",
        "too late",
        owner.pk,
    )
    assert done.finished_at
    again = reject_return(requested.pk, actor=owner, reason="other", expected_status="approved")
    assert again.decision_reason == "too late" and count("return_rejected") == 1
    assert VariantStock.objects.get(variant=variant).on_hand == stock
    assert Order.objects.get(pk=order.pk).status == "delivered"
    event = OrderEvent.objects.get(type="return_rejected")
    assert event.data == {"return_id": done.pk, "number": done.number} and event.reason == ""


def test_an_approved_return_can_be_rejected(order, owner):
    ret = make_return(order, owner)[0]
    assert (
        reject_return(ret.pk, actor=owner, reason="changed", expected_status="approved").status
        == "rejected"
    )


def test_stale_and_wrong_states(requested, owner):
    with pytest.raises(StaleOrder):
        approve_return(requested.pk, actor=owner, expected_status="approved")
    reject_return(requested.pk, actor=owner, reason="no", expected_status="requested")
    with pytest.raises(StaleOrder):
        approve_return(requested.pk, actor=owner, expected_status="requested")
    with pytest.raises(TransitionRefused):
        approve_return(requested.pk, actor=owner, expected_status="rejected")


def test_owner_only(requested, staff, owner, order):
    for call in (
        lambda: approve_return(requested.pk, actor=staff, expected_status="requested"),
        lambda: reject_return(requested.pk, actor=staff, reason="x", expected_status="requested"),
    ):
        with pytest.raises(PermissionDeniedError):
            call()
    User.objects.filter(pk=owner.pk).update(email=order.email)
    with pytest.raises(PermissionDeniedError, match="own order"):
        approve_return(requested.pk, actor=owner, expected_status="requested")
    assert CustomerReturn.objects.get().status == "requested"


def test_unknown_return(owner):
    with pytest.raises(ReturnNotFound):
        approve_return(999999, actor=owner, expected_status="requested")


def receive_raw(ret, back):
    """Stand-in for the receive step (A3b): the columns it writes."""
    value = D("25.00") * back
    CustomerReturnLine.objects.filter(customer_return=ret).update(
        qty_restock=back, qty_damaged=0, first_unit=1, value=value
    )
    CustomerReturn.objects.filter(pk=ret.pk).update(
        status="received", goods_value=value, received_at=timezone.now()
    )
    return CustomerReturn.objects.select_related("order").get(pk=ret.pk)


@pytest.mark.parametrize(
    ("qty", "reason", "shipping"),
    [
        (2, "damaged", True),
        (2, "changed_mind", True),  # the legal right of withdrawal gives the delivery fee back
        (1, "changed_mind", False),
        (2, "other", False),
        (1, "wrong_item", False),
    ],
)
def test_refund_suggestion(owner, staff, variant, qty, reason, shipping):
    order = delivered_online(owner, staff, variant, qty=2)
    ret = receive_raw(make_return(order, owner, qty=qty, reason=reason)[0], qty)
    # pickup has no fee and the money columns are frozen: give the loaded row one
    ret.order.shipping_fee, ret.order.total = D("5.00"), D("55.00")
    s = return_selectors.refund_suggestion(ret)
    assert s.goods_value == D("25.00") * qty and s.shipping_allowed is shipping
    assert s.shipping_fee == (D("5.00") if shipping else D("0.00"))
    # 50 was paid and 55 is due: the total never goes above the due, the unpaid part is credit
    assert s.max_total == D("55.00") and s.paid == D("50.00") and s.balance == D("5.00")
    assert s.total == s.goods_value + s.shipping_fee
    assert s.credit_only == D("5.00")


def test_a_late_part_ends_the_delivery_refund(owner, staff, variant):
    """Both halves must be withdrawn in time, whichever is received last."""
    order = delivered_online(owner, staff, variant, qty=2)
    late = receive_raw(make_return(order, owner, qty=1, reason="changed_mind")[0], 1)
    last = make_return(order, owner, qty=1, reason="changed_mind")[0]
    CustomerReturnLine.objects.filter(customer_return=last).update(
        qty_restock=1, qty_damaged=0, first_unit=2, value=D("25.00")
    )
    last.order.shipping_fee, last.order.delivery_method = D("5.00"), "standard"
    assert return_selectors.refund_suggestion(last).shipping_fee == D("5.00")
    # `last` was asked on day 2, the other half on day 20 (the row's date is frozen in the database)
    last.order.delivered_at = late.created_at - timedelta(days=20)
    last.created_at = last.order.delivered_at + timedelta(days=2)
    assert return_selectors.refund_suggestion(last).shipping_fee == D("0.00")


@pytest.mark.parametrize(
    ("method", "days", "fee"),
    [
        ("standard", 14, "9.00"),
        ("standard", 15, "0.00"),  # past the legal time: the shop's own policy, goods only
        ("express", 2, "5.90"),  # never more than standard delivery costs
    ],
)
def test_withdrawal_pays_back_standard_delivery(owner, staff, variant, method, days, fee):
    ShippingMethod.objects.filter(code="standard").update(fee=D("5.90"))
    order = delivered_online(owner, staff, variant, qty=1)
    ret = receive_raw(make_return(order, owner, qty=1, reason="changed_mind")[0], 1)
    ret.order.shipping_fee, ret.order.delivery_method = D("9.00"), method
    ret.created_at = ret.order.delivered_at + timedelta(days=days)
    assert return_selectors.refund_suggestion(ret).shipping_fee == D(fee)
