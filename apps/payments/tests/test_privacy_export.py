"""plan-007 T40: the personal-data export has every section and none of the secrets."""

import json

import pytest

from apps.accounts import privacy
from apps.accounts import privacy_services as ps
from apps.catalogue.models import WishlistItem
from apps.content.models import ContactMessage
from apps.orders.models import OrderLineCost
from apps.payments.tests.privacy_helpers import (
    attempt,
    event,
    pay_cash,
    pay_paypal,
    personal_order,
    verified_customer,
)

pytestmark = pytest.mark.django_db

SENTINELS = [
    "TOKENHASHSENTINEL",
    "PAYTOKENSENTINEL",
    "IPKEYSENTINEL",
    "SESSHASHSENTINEL",
    "ATTSESSSENTINEL",
    "REASONSENTINEL",
    "STAFFNOTESENTINEL",
    "REFSENTINEL",
    "CAPSENTINEL",
    "PPORDERSENTINEL",
    "8123.45",  # a cost field
]


def test_export_has_every_section_and_no_secret(variant):
    user = verified_customer()
    order = personal_order(user, variant)
    pay_cash(order, 10)
    order_row = pay_paypal(order, capture_id="CAPSENTINEL")
    assert order_row.pk
    from apps.orders.models import Payment

    Payment.objects.create(
        order=order, kind="payment", method="bank_transfer", amount=1, reference="REFSENTINEL",
        note="STAFFNOTESENTINEL",
    )  # fmt: skip
    event(order, "delivered")
    attempt(order, "failed", session_hash="ATTSESSSENTINEL",
            paypal_order_id="PPORDERSENTINEL")  # fmt: skip
    line = order.lines.get()
    OrderLineCost.objects.create(order_line=line, cost_total="8123.45", profit="1.23")
    WishlistItem.objects.create(user=user, product=line.variant.product)
    ContactMessage.objects.create(
        name="Maria", email=user.email.upper(), message="Hello shop, a question", language="it",
        privacy_version="1",
    )  # fmt: skip

    data = ps.export_personal_data(user)
    text = json.dumps(data)  # serialisable as is
    assert data["format"] == "nrgiftshop-personal-data/1" and data["generated_at"]
    assert {s.key for s in privacy.sections()} <= set(data)
    assert set(data) >= {"orders", "payments", "catalogue", "content", "notify", "accounts"}
    for sentinel in [*SENTINELS, user.password]:
        assert sentinel not in text
    # the personal data itself is there
    assert data["accounts"]["email"] == user.email
    assert data["accounts"]["addresses"][0]["street"] == "Via Roma 1"
    exported = data["orders"]["orders"][0]
    assert exported["name"] == "Maria Rossi"
    assert exported["lines"][0]["gift_note"] == "Auguri Maria"
    assert isinstance(exported["money"]["total"], str)
    assert data["catalogue"]["wishlist"][0]["product"]
    assert data["content"]["contact_messages"][0]["message"] == "Hello shop, a question"
    assert data["payments"]["payment_attempts"][0]["status"] == "failed"


def test_export_refuses_other_roles_and_erased_accounts(owner, variant):
    with pytest.raises(ps.NotCustomerError) as exc:
        ps.export_personal_data(owner)
    assert exc.value.status == 403
    user = verified_customer()
    pay_cash(personal_order(user, variant))
    assert ps.erase_customer(user).done
    with pytest.raises(ps.AlreadyErasedError) as again:
        ps.export_personal_data(user)
    assert again.value.status == 409
