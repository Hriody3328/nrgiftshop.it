"""plan-012 A3b: every reader of Partially returned / Returned and of an open return: privacy,
the label blocker, the hash sweep, linking, the tracking page and the shop setting."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.apps import apps
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts import privacy_services
from apps.orders.models import Order
from apps.orders.privacy import OrdersSection
from apps.orders.services import maintenance
from apps.orders.services.linking import link_guest_orders
from apps.orders.services.returns import reject_return
from apps.shop.errors import ValidationFailed as ShopValidationFailed
from apps.shop.models import ShopSettings
from apps.shop.services import settings as settings_service

from .return_helpers import (
    delivered_online,
    make_return,
    received_return,
    refund,
    rows_of,
)
from .test_linking import delivered_paid, is_verified, verified_customer

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def order(owner, staff, variant):
    return delivered_online(owner, staff, variant, qty=2)


def age(order, days):
    Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now() - timedelta(days=days))


def blockers(order):
    return privacy_services.erasure_blockers(order.user)


def test_an_open_return_blocks_erasure(order, owner, staff):
    assert "open_return" not in blockers(order)
    ret = make_return(order, staff)[0]
    age(order, 40)
    assert "open_return" in blockers(order)
    reject_return(ret.pk, actor=owner, reason="no", expected_status="requested")
    assert "open_return" not in blockers(order)
    with translation.override("it"):  # the storefront's text for the code
        text = translation.gettext("A return of one of your orders is not finished yet.")
        assert "reso" in text.lower()


def test_the_wait_follows_a_longer_return_window(order):
    age(order, 40)
    assert "return_window" not in blockers(order)
    ShopSettings.objects.filter(pk=1).update(return_window_days=60)
    assert "return_window" in blockers(order)
    ShopSettings.objects.filter(pk=1).update(return_window_days=10)
    age(order, 20)  # never shorter than the 30 days of the account rule
    assert "return_window" in blockers(order)


def test_a_full_return_with_the_shipping_kept_does_not_hold_erasure(order, owner):
    ret = received_return(order, owner, qty=2)
    refund(ret, owner, "40.00", {rows_of(order, "cash")[0].pk: D("40.00")}, adjust_reason="fee")
    assert Order.objects.get(pk=order.pk).status == "returned"
    assert "money_held" not in blockers(order) and "open_order" not in blockers(order)


def test_export_and_erase(order, owner):
    ret = make_return(order, owner, note="my note")[0]
    subject = privacy_services._subject(order.user)
    exported = OrdersSection().export(subject)["orders"][0]["returns"]
    assert exported[0]["number"] == ret.number and "cost" not in repr(exported)
    # what the shop noted on the return is data about the customer: the erase blanks it too
    assert exported[0]["staff_note"] == "my note"
    counts = OrdersSection().erase(subject)
    ret.refresh_from_db()
    assert counts["return_notes"] == 1 and ret.staff_note == ""


@pytest.mark.parametrize("status", ["partially_returned", "returned"])
def test_an_open_label_does_not_block_a_returned_order(order, status):
    apps.get_model("fulfilment", "Shipment").objects.create(
        order=order, source="sendcloud", status="label_pending"
    )
    assert "label_open" not in blockers(order)  # delivered
    Order.objects.filter(pk=order.pk).update(status=status)
    assert "label_open" not in blockers(order)


@pytest.mark.parametrize("status", ["partially_returned", "returned"])
def test_the_hashes_are_still_blanked_after_a_return(order, status):
    Order.objects.filter(pk=order.pk).update(
        status=status, placed_ip_key="ip", delivered_at=timezone.now() - timedelta(days=91)
    )
    maintenance.blank_hashes()
    assert Order.objects.get(pk=order.pk).placed_ip_key == ""


@pytest.mark.parametrize(("status", "granted"), [("partially_returned", True), ("returned", False)])
def test_linking_grants_verified_for_a_partial_return_only(status, granted):
    user = verified_customer()
    order = delivered_paid(user)
    Order.objects.filter(pk=order.pk).update(status=status)
    assert link_guest_orders(user) == 1
    assert is_verified(user) is granted


def test_the_customer_sees_labels_not_codes(client, order, owner, staff):
    ret = make_return(order, staff)[0]
    client.force_login(order.user)
    with translation.override("it"):
        url = reverse("storefront:order", args=[order.number])
    html = client.get(url).content.decode()
    assert "Reso richiesto" in html and "return_requested" not in html
    reject_return(ret.pk, actor=owner, reason="no", expected_status="requested")
    other = received_return(order, owner, qty=2)
    refund(other, owner, "50.00", {rows_of(order, "cash")[0].pk: D("50.00")})
    html = client.get(url).content.decode()
    for label in ("Reso non accettato", "Reso approvato", "Reso ricevuto", "Reso rimborsato"):
        assert label in html, label
    assert "return_received" not in html and "return_refunded" not in html


def payments_input(**kw):
    row = ShopSettings.objects.get(pk=1)
    names = settings_service.PaymentsInput.__dataclass_fields__
    values = {n: getattr(row, n) for n in names if n not in ("cod_caps", "return_window_days")}
    return settings_service.PaymentsInput(cod_caps=[], **values, **kw)


def save(owner, data):
    loaded = ShopSettings.objects.get(pk=1).payments_updated_at
    return settings_service.update_payments(actor=owner, loaded_at=loaded, data=data)


def test_the_return_window_setting(owner):
    assert save(owner, payments_input(return_window_days=45)).return_window_days == 45
    assert save(owner, payments_input()).return_window_days == 45  # not sent: kept
    for bad in (0, 13, 366):  # the law gives 14 days at least
        with pytest.raises(ShopValidationFailed) as e:
            save(owner, payments_input(return_window_days=bad))
        assert "return_window_days" in e.value.errors
