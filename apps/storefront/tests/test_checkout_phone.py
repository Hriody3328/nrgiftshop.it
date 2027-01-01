"""The courier needs a phone number: when the checkout asks for one, and when it does not."""

import pytest
from django.utils import translation

from apps.accounts.models import Address
from apps.orders.customer_selectors import NO_DUE
from apps.orders.tests.svc import make_customer
from apps.storefront.forms_checkout import CheckoutForm

NEEDED = "Enter a phone number for the delivery."
INVALID = "Enter a valid phone number."


def errors(user=None, **over):
    data = {
        "email": "buyer@example.test",
        "name": "Mario Rossi",
        "delivery_method": "standard",
        "street": "Via Roma 1",
        "cap": "50100",
        "city": "Firenze",
        "province": "FI",
        "payment_option": "A",
        "accept_terms": "on",
        **over,
    }
    with translation.override("en"):
        return {k: list(v) for k, v in CheckoutForm(data, user=user).errors.items()}


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ({}, {"phone": [NEEDED]}),
        ({"phone": "+39 333-123 4567"}, {}),
        ({"address_phone": "055 123456"}, {}),  # the recipient's is enough
        ({"phone": "123"}, {"phone": [INVALID]}),
        ({"address_phone": "-"}, {"address_phone": [INVALID]}),
        ({"phone": "3331234567", "address_phone": "1"}, {"address_phone": [INVALID]}),
        ({"delivery_method": "pickup"}, {}),
        ({"delivery_method": "pickup", "phone": "123"}, {}),  # optional in the shop
    ],
)
def test_phone_for_a_typed_address(given, expected):
    assert errors(**given) == expected


@pytest.mark.django_db
def test_phone_for_a_saved_address():
    user = make_customer()
    saved = Address.objects.get(user=user)
    Address.objects.filter(pk=saved.pk).update(phone="")
    chosen = {"saved_address": str(saved.pk)}
    assert errors(user, **chosen) == {"phone": [NEEDED]}
    assert errors(user, **chosen, phone="3331234567") == {}
    Address.objects.filter(pk=saved.pk).update(phone="3331234567")
    assert errors(user, **chosen) == {}


def test_nothing_is_asked_after_the_delivery():
    assert {"delivered", "partially_returned", "returned"} <= set(NO_DUE)
