"""T61: the Sendcloud label UI of the order detail page (create, check again, void, print, ship
without a tracking number, the carrier-delivered filter) and its guards."""

# ruff: noqa: F403, F405

from datetime import timedelta

import pytest
from django.core.files.storage import storages
from django.test import Client, override_settings
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.fulfilment.models import Shipment
from apps.orders.models import Order
from apps.shop.models import ShippingMethod

from .orders_fixtures import *

pytestmark = pytest.mark.django_db

FORM_MARK = 'name="weight_g"'
# apps.portal never imports integrations.sendcloud (import contract): load it by dotted path
FAKE = "integrations.sendcloud.fake"
make_parcel = import_string(f"{FAKE}.make_parcel")
Unknown = import_string("integrations.sendcloud.protocol.Unknown")
Rejected = import_string("integrations.sendcloud.protocol.Rejected")


@pytest.fixture(autouse=True)
def fake_sendcloud():
    client = import_string(f"{FAKE}.FakeSendcloudClient")
    client.reset()
    yield client
    client.reset()


@pytest.fixture(autouse=True)
def private_storage_in_tmp(tmp_path, settings):
    """Label PDFs go to a temporary folder, never to the real media/private folder (the model
    field keeps the storage it was built with, so it is swapped as well)."""
    settings.STORAGES = {
        **settings.STORAGES,
        "private": {
            "BACKEND": "config.storage.PrivateFileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "private")},
        },
    }
    field = Shipment._meta.get_field("label_file")
    original = field.storage
    field.storage = storages["private"]
    yield
    field.storage = original


@pytest.fixture
def sc_order(make_confirmed):
    ShippingMethod.objects.filter(code="standard").update(carrier="sendcloud")
    return make_confirmed()


def post(client, name, order, **fields):
    return client.post(url_of(name, order), fields)


def page(client, order) -> str:
    return client.get(url_of("order_detail", order)).content.decode()


def shown(client, response) -> list[str]:
    assert response.status_code == 303, response.status_code
    return follow_messages(client, response)


def refresh(order) -> Order:
    return Order.objects.get(pk=order.pk)


def live(order) -> Shipment:
    return Shipment.objects.exclude(status="voided").get(order=order)


def age(shipment: Shipment, minutes: int = 11) -> None:
    Shipment.objects.filter(pk=shipment.pk).update(
        created_at=timezone.now() - timedelta(minutes=minutes)
    )


# --- availability (F21) --------------------------------------------------------------------------
def test_label_form_is_offered_next_to_the_manual_form(staff_client, sc_order):
    html = page(staff_client, sc_order)
    assert FORM_MARK in html and "Create label" in html
    assert 'name="tracking_number"' in html and 'id="act-ship"' in html


def test_no_label_ui_when_the_carrier_is_not_sendcloud(staff_client, make_confirmed):
    order = make_confirmed()
    html = page(staff_client, order)
    assert FORM_MARK not in html and 'name="tracking_number"' in html


def test_no_label_ui_without_keys_and_post_creates_nothing(staff_client, sc_order, fake_sendcloud):
    with override_settings(SENDCLOUD_SECRET_KEY=""):
        html = page(staff_client, sc_order)
        assert FORM_MARK not in html and 'name="tracking_number"' in html
        msgs = shown(staff_client, post(staff_client, "order_label", sc_order))
    assert any("not available" in m for m in msgs)
    assert not Shipment.objects.exists() and not fake_sendcloud.calls_to("create_parcel")


# --- create, ship, void ----------------------------------
def test_create_label_then_ship_without_tracking_input(staff_client, sc_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", make_parcel(id=77, tracking_number="TRK-7777"))
    response = post(staff_client, "order_label", sc_order, weight_g="900")
    assert response["Location"].endswith(f"{sc_order.number}/#shipment")
    assert any("Label created" in m for m in shown(staff_client, response))
    assert live(sc_order).weight_g == 900
    html = page(staff_client, sc_order)
    assert "TRK-7777" in html and "Print label" in html and "Void label" in html
    assert FORM_MARK not in html and 'name="tracking_number"' not in html
    assert "Mark shipped" in html
    shown(staff_client, post(staff_client, "order_act", sc_order, action="ship"))
    assert refresh(sc_order).status == "shipped"


def test_bad_weight_is_a_message(staff_client, sc_order):
    msgs = shown(staff_client, post(staff_client, "order_label", sc_order, weight_g="999999"))
    assert any("between 1 and 70000" in m for m in msgs) and not Shipment.objects.exists()
    msgs = shown(staff_client, post(staff_client, "order_label", sc_order, weight_g="abc"))
    assert msgs and not Shipment.objects.exists()


def test_pending_then_check_again(staff_client, sc_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    msgs = shown(staff_client, post(staff_client, "order_label", sc_order))
    assert any("did not answer" in m for m in msgs)
    shipment = live(sc_order)
    html = page(staff_client, sc_order)
    assert "Waiting for Sendcloud" in html and "Check again" in html
    assert 'name="tracking_number"' not in html and "Mark shipped" not in html
    fake_sendcloud.script("find_parcels", Unknown("down"))
    msgs = shown(
        staff_client, post(staff_client, "order_label_lookup", sc_order, shipment_id=shipment.pk)
    )
    assert any("did not answer" in m for m in msgs)
    fake_sendcloud.script(
        "find_parcels",
        [
            make_parcel(
                id=5, tracking_number="TRK-5555", external_reference=str(shipment.external_ref)
            )
        ],
    )
    shown(staff_client, post(staff_client, "order_label_lookup", sc_order, shipment_id=shipment.pk))
    assert live(sc_order).status == "label_created"
    assert "Print label" in page(staff_client, sc_order)


def test_lookup_finding_nothing_allows_a_new_label(staff_client, sc_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shown(staff_client, post(staff_client, "order_label", sc_order))
    shipment = live(sc_order)
    age(shipment)
    fake_sendcloud.script("find_parcels", [])
    msgs = shown(
        staff_client, post(staff_client, "order_label_lookup", sc_order, shipment_id=shipment.pk)
    )
    assert any("create one again" in m for m in msgs)
    assert FORM_MARK in page(staff_client, sc_order)


def test_a_young_pending_label_is_not_confirmed_yet(staff_client, sc_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shown(staff_client, post(staff_client, "order_label", sc_order))
    shipment = live(sc_order)
    fake_sendcloud.script("find_parcels", [])
    msgs = shown(
        staff_client, post(staff_client, "order_label_lookup", sc_order, shipment_id=shipment.pk)
    )
    assert any("has not confirmed this label yet" in m for m in msgs)
    assert live(sc_order).status == "label_pending"
    assert "Waiting for Sendcloud" in page(staff_client, sc_order)


def test_rejected_shows_the_reason_and_create_works_again(staff_client, sc_order, fake_sendcloud):
    fake_sendcloud.script(
        "create_parcel",
        Rejected(
            "Sendcloud said: bad CAP 50100",
            status=400,
            code="invalid",
            field="/to_address/postal_code",
        ),
    )
    msgs = shown(staff_client, post(staff_client, "order_label", sc_order))
    assert any(
        "Sendcloud refused the label (HTTP 400 invalid /to_address/postal_code)." in m for m in msgs
    )
    assert not any("bad CAP" in m for m in msgs)  # Sendcloud's own text never reaches the page
    assert FORM_MARK in page(staff_client, sc_order)
    shown(staff_client, post(staff_client, "order_label", sc_order))
    assert live(sc_order).status == "label_created"


def test_void_needs_a_reason_then_frees_the_order(staff_client, sc_order, fake_sendcloud):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    shipment = live(sc_order)
    msgs = shown(
        staff_client,
        post(staff_client, "order_label_void", sc_order, shipment_id=shipment.pk, reason=""),
    )
    assert any("reason" in m.lower() for m in msgs) and live(sc_order).pk == shipment.pk
    msgs = shown(
        staff_client,
        post(staff_client, "order_label_void", sc_order, shipment_id=shipment.pk, reason="wrong"),
    )
    assert any("cancelled" in m for m in msgs)
    assert fake_sendcloud.calls_to("cancel_parcel")
    assert FORM_MARK in page(staff_client, sc_order)


def test_void_with_no_answer_changes_nothing(staff_client, sc_order, fake_sendcloud):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    shipment = live(sc_order)
    fake_sendcloud.script("cancel_parcel", Unknown("down"))
    msgs = shown(
        staff_client,
        post(staff_client, "order_label_void", sc_order, shipment_id=shipment.pk, reason="x"),
    )
    assert any("Nothing changed" in m for m in msgs) and live(sc_order).status == "label_created"


def test_void_after_shipped_is_refused(staff_client, sc_order):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    shipment = live(sc_order)
    shown(staff_client, post(staff_client, "order_act", sc_order, action="ship"))
    assert "Void label" not in page(staff_client, sc_order)
    msgs = shown(
        staff_client,
        post(staff_client, "order_label_void", sc_order, shipment_id=shipment.pk, reason="x"),
    )
    assert any("cannot be cancelled" in m for m in msgs)
    assert live(sc_order).status != "voided"


def test_a_shipment_of_another_order_is_not_touched(staff_client, sc_order, make_confirmed):
    other = make_confirmed()
    shown(staff_client, post(staff_client, "order_label", other))
    foreign = live(other)
    msgs = shown(
        staff_client,
        post(staff_client, "order_label_void", sc_order, shipment_id=foreign.pk, reason="x"),
    )
    assert any("changed" in m for m in msgs) and live(other).status == "label_created"


def test_a_pending_shipment_of_another_order_is_not_looked_up(
    staff_client, sc_order, make_confirmed, fake_sendcloud
):
    other = make_confirmed()
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shown(staff_client, post(staff_client, "order_label", other))
    foreign = live(other)
    assert foreign.status == "label_pending"
    age(foreign)
    fake_sendcloud.script("find_parcels", [])
    msgs = shown(
        staff_client, post(staff_client, "order_label_lookup", sc_order, shipment_id=foreign.pk)
    )
    assert any("changed" in m for m in msgs)
    assert live(other).status == "label_pending" and not fake_sendcloud.calls_to("find_parcels")


def test_carrier_status_is_shown(staff_client, sc_order):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    Shipment.objects.filter(order=sc_order).update(
        status="problem", carrier_status_text="Address not found"
    )
    html = page(staff_client, sc_order)
    assert "Address not found" in html and "p-pill warn" in html
    assert "Void label" in html and "Print label" in html  # a problem label still has its PDF
    # no dead Ship button: the sticky bar and the manual form are gone (nothing to ship yet)
    assert 'id="act-ship"' not in html and 'href="#act-ship"' not in html
    assert "o-sticky" not in html


# --- the PDF -----------------------------------------------------------------------------
def test_pdf_for_staff_and_owner(staff_client, owner_client, sc_order):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    for client in (staff_client, owner_client):
        response = client.get(url_of("order_label_pdf", sc_order))
        assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
        assert "no-store" in response["Cache-Control"]
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["Content-Security-Policy"] == "sandbox"
        assert response["Content-Disposition"].startswith("inline")
        assert response.content.startswith(b"%PDF")


def test_pdf_access(client, staff, customer, sc_order, staff_client):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    url = url_of("order_label_pdf", sc_order)
    assert client.get(url).status_code == 302
    client.force_login(customer)
    assert client.get(url).status_code == 403


def test_pdf_404_without_a_label_or_for_another_order(
    staff_client, sc_order, make_confirmed, fake_sendcloud
):
    assert staff_client.get(url_of("order_label_pdf", sc_order)).status_code == 404
    other = make_confirmed()
    shown(staff_client, post(staff_client, "order_label", other))
    assert staff_client.get(url_of("order_label_pdf", sc_order)).status_code == 404
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shown(staff_client, post(staff_client, "order_label", sc_order))
    assert staff_client.get(url_of("order_label_pdf", sc_order)).status_code == 404  # pending


def test_pdf_sendcloud_failure_is_a_502_page(staff_client, sc_order, fake_sendcloud):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    fake_sendcloud.script("label_pdf", Unknown("down"))
    response = staff_client.get(url_of("order_label_pdf", sc_order))
    assert response.status_code == 502
    assert "no-store" in response["Cache-Control"]
    assert url_of("order_detail", sc_order) in response.content.decode()


# --- guards ----------------------------------
def test_staff_own_order_is_403(staff, staff_client, make_confirmed):
    ShippingMethod.objects.filter(code="standard").update(carrier="sendcloud")
    order = make_confirmed(email=staff.email)
    assert post(staff_client, "order_label", order).status_code == 403
    assert not Shipment.objects.exists()


def test_customer_and_anonymous_cannot_post(client, customer, sc_order):
    assert post(client, "order_label", sc_order).status_code == 302
    client.force_login(customer)
    assert post(client, "order_label", sc_order).status_code == 403
    assert not Shipment.objects.exists()


@pytest.mark.parametrize("name", ["order_label", "order_label_void", "order_label_lookup"])
def test_get_on_post_routes_is_405(staff_client, sc_order, name):
    assert staff_client.get(url_of(name, sc_order)).status_code == 405


def test_post_on_the_pdf_route_is_405(staff_client, sc_order):
    assert staff_client.post(url_of("order_label_pdf", sc_order)).status_code == 405


@pytest.mark.parametrize("name", ["order_label", "order_label_void", "order_label_lookup"])
def test_csrf_is_enforced(staff, sc_order, name):
    client = Client(enforce_csrf_checks=True)
    client.force_login(staff)
    assert client.post(url_of(name, sc_order), {"shipment_id": "1"}).status_code == 403
    assert not Shipment.objects.exists()


# --- list filter and budgets ----------------------------------
def test_carrier_delivered_filter(staff_client, sc_order, make_confirmed):
    other = make_confirmed()
    for order in (sc_order, other):
        shown(staff_client, post(staff_client, "order_label", order))
        shown(staff_client, post(staff_client, "order_act", order, action="ship"))
    Shipment.objects.filter(order=sc_order).update(status="delivered_by_carrier")
    base = url_of("orders")
    both = staff_client.get(base)
    assert {r["number"] for r in both.context["rows"]} >= {sc_order.number, other.number}
    assert "Carrier delivered" in both.content.decode()
    response = staff_client.get(base + "?f=carrier_delivered&f=bogus")
    assert [r["number"] for r in response.context["rows"]] == [sc_order.number]
    html = response.content.decode()
    from apps.orders.selectors import balance

    assert ('value="deliver"' in html) == (balance(sc_order).balance == 0)
    assert ("Open order" in html) == (balance(sc_order).balance != 0)
    assert 'name="f" value="carrier_delivered" checked' in html
    assert staff_client.get(base + "?f=bogus").context["query"].filters == ()


def test_carrier_delivered_row_delivers_in_one_tap(staff_client, staff, sc_order):
    from apps.orders.selectors import balance
    from apps.orders.services import ledger

    shown(staff_client, post(staff_client, "order_label", sc_order))
    shown(staff_client, post(staff_client, "order_act", sc_order, action="ship"))
    Shipment.objects.filter(order=sc_order).update(status="delivered_by_carrier")
    url = url_of("orders") + "?f=carrier_delivered"
    due = balance(sc_order).balance
    if due > 0:  # an unpaid balance: no Deliver button, a link to the order instead
        assert 'value="deliver"' not in staff_client.get(url).content.decode()
        ledger.record_staff_payment(
            sc_order.pk,
            method="cash",
            amount=due,
            reference="",
            actor=staff,
            expected_balance=due,
        )
    response = staff_client.get(url)
    assert 'value="deliver"' in response.content.decode()
    row = response.context["rows"][0]
    shown(staff_client, staff_client.post(row["act_url"], {"action": "deliver", "next": url}))
    assert refresh(sc_order).status == "delivered"
    assert staff_client.get(url).context["rows"] == []


def test_list_query_budget_with_several_rows(
    staff_client, sc_order, make_confirmed, django_assert_max_num_queries
):
    for order in (sc_order, make_confirmed(), make_confirmed()):
        shown(staff_client, post(staff_client, "order_label", order))
        shown(staff_client, post(staff_client, "order_act", order, action="ship"))
        Shipment.objects.filter(order=order).update(status="delivered_by_carrier")
    url = url_of("orders") + "?f=carrier_delivered"
    assert len(staff_client.get(url).context["rows"]) == 3
    # 2 of them are the Online badge (marker + one COUNT)
    with django_assert_max_num_queries(12):
        assert staff_client.get(url).status_code == 200


def test_detail_query_budgets(staff_client, sc_order, django_assert_max_num_queries):
    # "Create label" offered (no shipment yet), then a created label
    staff_client.get(url_of("order_detail", sc_order))
    with django_assert_max_num_queries(25):
        response = staff_client.get(url_of("order_detail", sc_order))
    assert FORM_MARK in response.content.decode()
    shown(staff_client, post(staff_client, "order_label", sc_order))
    staff_client.get(url_of("order_detail", sc_order))
    with django_assert_max_num_queries(25):
        assert staff_client.get(url_of("order_detail", sc_order)).status_code == 200


def test_new_templates_have_no_inline_script_or_style(staff_client, sc_order):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    for html in (page(staff_client, sc_order), staff_client.get(url_of("orders")).content.decode()):
        assert "<script>" not in html and ' style="' not in html


# --- review round 2 ----------------------------------------------------------------------------
def test_no_dead_ship_button_for_a_pending_or_problem_label(staff_client, sc_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shown(staff_client, post(staff_client, "order_label", sc_order))
    html = page(staff_client, sc_order)
    assert "o-sticky" not in html and 'href="#act-ship"' not in html
    Shipment.objects.filter(order=sc_order).update(status="problem", sendcloud_parcel_id=9)
    html = page(staff_client, sc_order)
    assert "o-sticky" not in html and 'href="#act-ship"' not in html
    assert "Void label" in html


def test_row_deliver_only_for_a_settled_shipped_order(sc_order):
    from decimal import Decimal

    from apps.portal.orders import present

    def row(**changes):
        order = Order.objects.get(pk=sc_order.pk)
        order.status = changes.pop("status", "shipped")
        order.needs_review = changes.pop("needs_review", False)
        order.paid_sum = order.total + changes.pop("extra", Decimal("0"))
        order.credit_sum = Decimal("0")
        return present.list_row(order)

    assert row()["can_deliver"] is True
    assert row(extra=Decimal("5"))["can_deliver"] is False  # overpaid
    assert row(extra=Decimal("-1"))["can_deliver"] is False  # still due
    assert row(needs_review=True)["can_deliver"] is False
    assert row(status="confirmed")["can_deliver"] is False


def test_row_without_deliver_is_a_neutral_open_order_link(sc_order):
    from decimal import Decimal

    from django.template.loader import render_to_string
    from django.utils import translation

    from apps.portal.orders import present

    order = Order.objects.get(pk=sc_order.pk)
    order.status = "shipped"
    order.paid_sum = order.total + Decimal("5")  # overpaid
    order.credit_sum = Decimal("0")
    with translation.override("en"):
        html = render_to_string(
            "portal/orders/_rows.html",
            {
                "rows": [present.list_row(order)],
                "deliver_in_rows": True,
                "return_url": "/portal/orders/",
            },
        )
    assert 'value="deliver"' not in html and "Payment due" not in html
    assert "Open order" in html


@pytest.fixture
def own_label(staff, make_confirmed):
    """The staff member's own order (same email) with a label somebody else made."""
    ShippingMethod.objects.filter(code="standard").update(carrier="sendcloud")
    order = make_confirmed(email=staff.email)
    Shipment.objects.create(
        order=order,
        source="sendcloud",
        status="label_created",
        sendcloud_parcel_id=4242,
        carrier_code="brt",
        carrier_name="BRT",
        tracking_number="TRK-4242",
        weight_g=500,
    )
    return order


def test_own_order_hides_void_and_check_again_and_label_posts_are_403(staff_client, own_label):
    html = page(staff_client, own_label)
    assert "Void label" not in html and "Check again" not in html
    shipment = live(own_label)
    for name, extra in (("order_label_void", {"reason": "x"}), ("order_label_lookup", {})):
        response = post(staff_client, name, own_label, shipment_id=shipment.pk, **extra)
        assert response.status_code == 403
    Shipment.objects.filter(pk=shipment.pk).update(status="label_pending")
    assert "Check again" not in page(staff_client, own_label)
    assert (
        post(staff_client, "order_label_lookup", own_label, shipment_id=shipment.pk).status_code
        == 403
    )


def test_print_link_only_while_the_pdf_route_answers(staff_client, sc_order):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    shown(staff_client, post(staff_client, "order_act", sc_order, action="ship"))
    assert "Print label" in page(staff_client, sc_order)
    Order.objects.filter(pk=sc_order.pk).update(shipped_at=timezone.now() - timedelta(days=31))
    assert "Print label" not in page(staff_client, sc_order)
    assert staff_client.get(url_of("order_label_pdf", sc_order)).status_code == 404


def test_pdf_is_404_for_a_final_order(staff_client, sc_order):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    assert staff_client.get(url_of("order_label_pdf", sc_order)).status_code == 200
    Order.objects.filter(pk=sc_order.pk).update(status="delivered")
    assert staff_client.get(url_of("order_label_pdf", sc_order)).status_code == 404


def test_void_after_a_race_tells_the_label_is_cancelled_and_add_tracking(
    staff_client, sc_order, monkeypatch
):
    from apps.fulfilment.services import labels

    shown(staff_client, post(staff_client, "order_label", sc_order))
    shipment = live(sc_order)

    def shipped_during_the_call(*_args, **_kwargs):
        Order.objects.filter(pk=sc_order.pk).update(status="shipped")

    monkeypatch.setattr(labels, "_cancel_at_sendcloud", shipped_during_the_call)
    msgs = shown(
        staff_client,
        post(staff_client, "order_label_void", sc_order, shipment_id=shipment.pk, reason="x"),
    )
    assert any("shipped meanwhile" in m for m in msgs)
    assert live(sc_order).status == "problem"


def test_shipped_order_without_a_live_shipment_can_add_a_tracking_number(staff_client, sc_order):
    shown(staff_client, post(staff_client, "order_label", sc_order))
    shown(staff_client, post(staff_client, "order_act", sc_order, action="ship"))
    Shipment.objects.filter(order=sc_order).update(
        status="voided", voided_at=timezone.now(), void_reason="cancelled"
    )
    html = page(staff_client, sc_order)
    assert "Add tracking number" in html
    assert 'name="expected_shipment_id" value="0"' in html
    msgs = shown(
        staff_client,
        post(
            staff_client,
            "order_act",
            sc_order,
            action="retrack",
            carrier="brt",
            tracking_number="TRK-9999",
            reason="label was cancelled",
            expected_shipment_id="0",
        ),
    )
    assert any("Tracking number changed" in m for m in msgs)
    new = live(sc_order)
    assert new.tracking_number == "TRK-9999" and new.source != "sendcloud"
    assert "Change tracking number" in page(staff_client, sc_order)


def test_the_next_step_is_shown_after_a_hand_typed_tracking_number(staff_client, make_confirmed):
    """A Standard order shipped without a bought label lost its main button (2027-01-01)."""
    order = make_confirmed("standard")
    sent = {"action": "ship", "carrier": "brt", "tracking_number": "123456789"}
    shown(staff_client, post(staff_client, "order_act", order, **sent))
    assert refresh(order).status == "shipped"
    assert staff_client.get(url_of("order_detail", order)).context["primary"] == "collect"
    from apps.orders.tests.svc import paypal_in

    paypal_in(order, order.total)
    assert staff_client.get(url_of("order_detail", order)).context["primary"] == "deliver"
