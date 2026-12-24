"""plan-022 R1-14: ANY non-voided shipment (also label_pending and problem) stops a details edit."""

import pytest
from django.utils import timezone

from apps.fulfilment import hooks as fulfilment_hooks
from apps.fulfilment.models import Shipment
from apps.orders import details_selectors, hooks
from apps.orders.errors import TransitionRefused
from apps.orders.services import details
from apps.orders.tests.factories import make_order

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


def _edit(order, actor, **values):
    version = details_selectors.details_version(order.pk)
    return details.edit_details(order, actor=actor, values=values, details_version=version)


def _order():
    return make_order(
        name="Maria", status="confirmed", addr_street="Via Roma 1", addr_cap="50100",
        addr_city="Firenze", addr_province="FI",
    )  # fmt: skip


def test_the_hook_is_registered_by_fulfilment():
    assert fulfilment_hooks.details_edit_check in hooks._details_edit_check


@pytest.mark.parametrize("status", ["label_pending", "label_created", "problem"])
def test_any_live_shipment_refuses_the_edit(staff, status):
    order = _order()
    Shipment.objects.create(
        order=order,
        source="sendcloud",
        status=status,
        sendcloud_parcel_id=None if status == "label_pending" else 77,
    )
    with pytest.raises(TransitionRefused):
        _edit(order, staff, name="X")
    assert not details_selectors.can_edit_details(order, staff)


def test_a_voided_shipment_does_not_block(staff):
    order = _order()
    Shipment.objects.create(
        order=order, source="sendcloud", status="voided", voided_at=timezone.now()
    )
    _edit(order, staff, name="After void")
    assert details_selectors.can_edit_details(order, staff)
