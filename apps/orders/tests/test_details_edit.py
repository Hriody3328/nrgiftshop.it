"""plan-022 WP4: `edit_details` (statuses, fields, CAP zone, shipment refusal, owner-only address
once paid, stale / idempotent, PII-free event, customer mail, owner alert, export / erase)."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounts.privacy import Subject
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders import details_selectors, hooks
from apps.orders.errors import (
    PermissionDeniedError,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderDetailChange, OrderEvent
from apps.orders.privacy import OrdersSection
from apps.orders.services import details
from apps.orders.tests.factories import make_order, make_payment
from apps.shop.models import CapKind, CapZone

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal

ADDRESS = {
    "addr_recipient": "Maria Rossi",
    "addr_street": "Via Roma 1",
    "addr_cap": "50100",
    "addr_city": "Firenze",
    "addr_province": "FI",
    "addr_phone": "333 1111111",
    "addr_notes": "Ring twice",
}


def _order(**kw) -> Order:
    return make_order(**{"name": "Maria Rossi", "phone": "333 0000000", **ADDRESS, **kw})


def _edit(order, actor, version=None, **values):
    version = details_selectors.details_version(order.pk) if version is None else version
    return details.edit_details(order, actor=actor, values=values, details_version=version)


def test_new_order_all_fields_change_and_are_recorded(staff):
    order = _order()
    result = _edit(order, staff, name="Maria Bianchi", addr_street="Via Dante 2", addr_cap="50122")
    assert result.changed == ("name", "addr_street", "addr_cap")
    order.refresh_from_db()
    assert (order.name, order.addr_street, order.addr_cap) == (
        "Maria Bianchi",
        "Via Dante 2",
        "50122",
    )
    rows = list(OrderDetailChange.objects.filter(order=order))
    assert [(r.field, r.old, r.new) for r in rows] == [
        ("name", "Maria Rossi", "Maria Bianchi"),
        ("addr_street", "Via Roma 1", "Via Dante 2"),
        ("addr_cap", "50100", "50122"),
    ]
    assert all(r.user_id == staff.pk for r in rows)
    assert details_selectors.details_version(order.pk) == 3


def test_confirmed_order_is_editable_and_the_email_never(staff):
    order = _order(status="confirmed")
    _edit(order, staff, phone="333 9999999")
    with pytest.raises(ValidationFailed) as exc:
        _edit(order, staff, email="other@example.test")
    assert "email" in exc.value.errors
    order.refresh_from_db()
    assert order.phone == "333 9999999" and order.email == "buyer@example.test"


@pytest.mark.parametrize("status", ["shipped", "delivered", "cancelled", "expired", "rejected"])
def test_other_statuses_are_refused(staff, status):
    order = _order(status=status)
    with pytest.raises(TransitionRefused):
        _edit(order, staff, name="X")


def test_ready_for_pickup_allows_name_and_phone_only(staff):
    order = _order(status="ready_for_pickup", delivery_method="pickup", payment_option="C")
    _edit(order, staff, name="New Name", phone="333 5555555")
    with pytest.raises(TransitionRefused):
        _edit(order, staff, addr_street="Via Nuova 3")


def test_pickup_order_has_no_address_fields(staff):
    order = _order(delivery_method="pickup", payment_option="C")
    assert details_selectors.edit_access(order, staff).fields == {"name", "phone"}
    with pytest.raises(TransitionRefused):
        _edit(order, staff, addr_city="Pisa")


def test_store_order_is_refused(staff):
    order = make_order(channel="store", email=None, delivery_method=None, payment_option=None)
    with pytest.raises(TransitionRefused):
        _edit(order, staff, name="X")
    assert not details_selectors.can_edit_details(order, staff)


def test_customer_and_own_order_are_refused(staff, customer):
    order = _order()
    with pytest.raises(PermissionDeniedError):
        _edit(order, customer, name="X")
    mine = _order(email=staff.email)
    with pytest.raises(PermissionDeniedError):
        _edit(mine, staff, name="X")
    assert not details_selectors.can_edit_details(mine, staff)


def test_name_is_required_and_text_is_bounded(staff):
    order = _order()
    with pytest.raises(ValidationFailed) as exc:
        _edit(order, staff, name="  ")
    assert "name" in exc.value.errors
    with pytest.raises(ValidationFailed) as exc:
        _edit(order, staff, addr_notes="x" * 301)
    assert "addr_notes" in exc.value.errors


def test_address_must_stay_valid(staff):
    order = _order()
    with pytest.raises(ValidationFailed) as exc:
        _edit(order, staff, addr_cap="5010")
    assert "addr_street" in exc.value.errors
    with pytest.raises(ValidationFailed) as exc:
        _edit(order, staff, addr_province="F")
    assert "addr_province" in exc.value.errors
    order.refresh_from_db()
    assert order.addr_cap == "50100" and order.addr_province == "FI"


def test_a_phone_edit_is_not_blocked_by_a_bad_stored_address(staff):
    order = _order(addr_province="")
    _edit(order, staff, phone="333 4444444")
    order.refresh_from_db()
    assert order.phone == "333 4444444"


@pytest.fixture
def express_zone(db):
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50122")
    CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")


def test_express_cap_must_stay_in_the_zone(staff, express_zone):
    order = _order(delivery_method="express")
    _edit(order, staff, addr_cap="50122")  # inside express_caps (option A)
    with pytest.raises(ValidationFailed) as exc:
        _edit(order, staff, addr_cap="20100")
    assert "addr_cap" in exc.value.errors


def test_express_pay_later_needs_the_cod_zone_too(staff, express_zone):
    order = _order(delivery_method="express", payment_option="C")
    with pytest.raises(ValidationFailed):
        _edit(order, staff, addr_cap="50122")  # express yes, cod no
    order.refresh_from_db()
    assert order.addr_cap == "50100"


def test_cap_rule_runs_only_when_the_cap_changes(staff, express_zone):
    order = _order(delivery_method="express", payment_option="C")
    CapZone.objects.filter(kind=CapKind.EXPRESS).delete()  # the owner trimmed the zone later
    _edit(order, staff, addr_notes="Leave at the door")
    order.refresh_from_db()
    assert order.addr_notes == "Leave at the door"


def test_standard_order_needs_only_a_valid_cap(staff):
    order = _order()
    _edit(order, staff, addr_cap="20100")
    order.refresh_from_db()
    assert order.addr_cap == "20100"


def test_a_registered_check_refuses_the_edit_and_hides_the_link(staff):
    saved = hooks.registered_hooks()
    try:

        def refuse(order):
            raise TransitionRefused("a label exists")

        hooks.register_details_edit_check(refuse)
        order = _order(status="confirmed")
        with pytest.raises(TransitionRefused, match="a label exists"):
            _edit(order, staff, name="X")
        assert not details_selectors.can_edit_details(order, staff)
    finally:
        hooks.restore_hooks(saved)


def test_once_paid_only_the_owner_changes_the_address(staff, owner):
    order = _order(status="confirmed")
    make_payment(order, amount=D("10.00"))
    assert details_selectors.edit_access(order, staff).fields == {"name", "phone", "addr_notes"}
    _edit(order, staff, name="Staff Name", phone="333 7777777", addr_notes="Call first")
    with pytest.raises(PermissionDeniedError):
        _edit(order, staff, addr_street="Via Fake 9")
    order.refresh_from_db()
    assert order.addr_street == "Via Roma 1"
    _edit(order, owner, addr_street="Via Owner 9")
    order.refresh_from_db()
    assert order.addr_street == "Via Owner 9"


def test_unpaid_staff_may_change_the_address(staff):
    order = _order()
    assert "addr_street" in details_selectors.edit_access(order, staff).fields


def test_stale_stamp_is_refused_and_writes_nothing(staff, owner):
    order = _order()
    stamp = details_selectors.details_version(order.pk)
    _edit(order, owner, version=stamp, name="Owner Was First")
    with pytest.raises(StaleOrder):
        _edit(order, staff, version=stamp, name="Staff Late")
    order.refresh_from_db()
    assert order.name == "Owner Was First"
    assert OrderDetailChange.objects.filter(order=order).count() == 1


def test_identical_resubmit_is_a_success_and_writes_nothing(staff):
    order = _order()
    stamp = details_selectors.details_version(order.pk)
    first = _edit(order, staff, version=stamp, name="Once")
    again = _edit(order, staff, version=stamp, name="Once")  # a double tap, old stamp
    assert first.changed == ("name",) and again.changed == ()
    assert OrderDetailChange.objects.filter(order=order).count() == 1
    assert OrderEvent.objects.filter(order=order, type="details_edited").count() == 1


def test_unchanged_field_with_odd_spacing_is_not_an_edit(staff):
    order = _order(name="Mario  Rossi")
    result = _edit(order, staff, name="Mario Rossi", phone="333 9999999")
    assert result.changed == ("phone",)
    order.refresh_from_db()
    assert order.name == "Mario  Rossi"  # an untouched field is not rewritten
    assert [r.field for r in OrderDetailChange.objects.filter(order=order)] == ["phone"]
    mail = NotificationOutbox.objects.get(template="order_details_changed")
    assert mail.context["fields"] == ["Telefono"]


def test_lowercase_stored_province_is_not_a_change(staff):
    order = _order(addr_province="fi")
    result = _edit(order, staff, addr_province="FI")
    assert result.changed == ()
    assert _edit(order, staff, addr_province="fi").changed == ()
    order.refresh_from_db()
    assert order.addr_province == "fi"


def test_province_is_upper_cased_when_it_changes(staff):
    order = _order()
    result = _edit(order, staff, addr_province="pi")
    assert result.changed == ("addr_province",)
    order.refresh_from_db()
    assert order.addr_province == "PI"


def test_event_and_log_hold_field_names_only(staff):
    order = _order()
    _edit(order, staff, name="Secret Person", addr_street="Via Segreta 5")
    event = OrderEvent.objects.get(order=order, type="details_edited")
    assert event.data == {"fields": ["name", "addr_street"]}
    assert event.reason == ""
    entry = ActivityLog.objects.get(action="order.details_edited", object_id=order.pk)
    assert entry.data == {"fields": ["name", "addr_street"]}
    blob = f"{event.data}{event.reason}{entry.data}"
    assert "Secret" not in blob and "Segreta" not in blob
    assert OrderDetailChange.objects.get(order=order, field="name").at == event.at


def test_customer_mail_lists_field_names_only(staff):
    order = _order(language="en")
    _edit(order, staff, addr_street="Via Segreta 5", addr_cap="50122")
    mail = NotificationOutbox.objects.get(template="order_details_changed")
    assert mail.to_address == "buyer@example.test"
    assert mail.context["fields"] == ["Street", "CAP"]
    assert "Segreta" not in str(mail.context) and "50122" not in str(mail.context)
    event = OrderEvent.objects.get(order=order, type="details_edited")
    assert mail.dedupe_key == f"order-{order.pk}-details_edited-{event.pk}"


def test_italian_mail_uses_italian_labels(staff):
    order = _order(language="it")
    _edit(order, staff, addr_city="Pisa")
    mail = NotificationOutbox.objects.get(template="order_details_changed")
    assert mail.context["fields"] == ["Città"]


def test_two_edits_queue_two_mails(staff):
    order = _order()
    _edit(order, staff, name="A")
    _edit(order, staff, name="B")
    assert NotificationOutbox.objects.filter(template="order_details_changed").count() == 2


def _alerts(order):
    return NotificationOutbox.objects.filter(
        template="generic", context__title="Delivery details changed"
    )


def test_owner_alert_only_when_money_is_on_the_order(staff, owner):
    order = _order()
    _edit(order, staff, name="Unpaid change")
    assert not _alerts(order).exists()
    make_payment(order, amount=D("10.00"))
    _edit(order, staff, phone="333 8888888")
    alert = _alerts(order).get()
    assert alert.to_user_id == owner.pk
    assert order.number in alert.context["message"] and "Phone" in alert.context["message"]
    assert "333 8888888" not in str(alert.context)


def test_change_rows_are_append_only_except_the_erase_blanking(staff):
    order = _order()
    _edit(order, staff, name="Fresh")
    row = OrderDetailChange.objects.get(order=order)
    with pytest.raises(IntegrityError), transaction.atomic():
        OrderDetailChange.objects.filter(pk=row.pk).update(new="tampered")
    with pytest.raises(IntegrityError), transaction.atomic():
        OrderDetailChange.objects.filter(pk=row.pk).update(field="phone", old="", new="")
    with pytest.raises(IntegrityError), transaction.atomic():
        row.delete()
    OrderDetailChange.objects.filter(pk=row.pk).update(old="", new="")
    row.refresh_from_db()
    assert (row.old, row.new) == ("", "")
    # the CHECK keeps the field names to the editable set
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            "INSERT INTO orders_orderdetailchange (order_id, field, old, new, at) "
            "VALUES (%s, 'email', '', '', now())",
            [order.pk],
        )


def _subject(user):
    return Subject(user_id=user.pk, emails=frozenset({"buyer@example.test"}))


def test_export_includes_the_change_rows(staff, customer):
    order = _order(user=customer, email="buyer@example.test")
    _edit(order, staff, name="Exported")
    data = OrdersSection().export(_subject(customer))
    changes = data["orders"][0]["detail_changes"]
    assert [(c["field"], c["old"], c["new"]) for c in changes] == [
        ("name", "Maria Rossi", "Exported")
    ]


def test_erase_keeps_cap_province_and_blanks_the_change_values(staff, customer):
    order = _order(user=customer, email="buyer@example.test", status="delivered")
    Order.objects.filter(pk=order.pk).update(status="confirmed")
    _edit(order, staff, name="Erase Me", addr_street="Via Cancella 1")
    Order.objects.filter(pk=order.pk).update(status="delivered")
    section = OrdersSection()
    subject = _subject(customer)
    section.lock(subject)
    counts = section.erase(subject)
    order.refresh_from_db()
    # plan-007 Q2: the CAP and the province are kept by the erase
    assert (order.addr_cap, order.addr_province) == ("50100", "FI")
    assert (order.addr_street, order.name) == ("", "")
    assert counts["detail_changes"] == 2
    assert set(OrderDetailChange.objects.filter(order=order).values_list("old", "new")) == {
        ("", "")
    }
    assert OrderDetailChange.objects.filter(order=order).count() == 2


def test_every_editable_field_has_a_label_and_a_limit():
    from apps.orders.models import DETAIL_FIELDS

    assert set(details_selectors.FIELD_LABELS) == set(DETAIL_FIELDS) == set(details.LIMITS)
