"""Payments saves alert the other active owners (notify registers the hook in ready())."""

from decimal import Decimal

import pytest

from apps.notify.models import NotificationOutbox
from apps.shop.models import ShopSettings
from apps.shop.services import settings as svc

pytestmark = pytest.mark.django_db


def _data(**kw) -> svc.PaymentsInput:
    base = {
        "option_b_enabled": True,
        "option_c_enabled": True,
        "deposit_pct": 30,
        "deposit_min": Decimal("10.00"),
        "deposit_full_below": Decimal("0.00"),
        "pay_later_limit": Decimal("150.00"),
        "purchase_rates_include_vat": True,
        "cod_caps": "",
    }
    return svc.PaymentsInput(**{**base, **kw})


def test_other_owner_is_alerted_not_the_actor(make_user):
    owner = make_user("owner@example.test", "owner")
    other = make_user("second@example.test", "owner")
    shop = ShopSettings.objects.get(pk=1)
    svc.update_payments(actor=owner, loaded_at=shop.payments_updated_at, data=_data(deposit_pct=35))
    rows = list(NotificationOutbox.objects.all())
    assert [r.to_user_id for r in rows] == [other.pk]
    assert "Deposit (%): 30 -> 35" in rows[0].context["message"]


def test_no_alert_for_other_sections_or_noop(make_user):
    owner = make_user("owner@example.test", "owner")
    make_user("second@example.test", "owner")
    shop = ShopSettings.objects.get(pk=1)
    svc.update_shop_info(actor=owner, loaded_at=shop.shop_info_updated_at, shop_name="Renamed")
    svc.update_payments(actor=owner, loaded_at=shop.payments_updated_at, data=_data())
    assert not NotificationOutbox.objects.exists()


def test_alert_is_in_english_for_an_owner_with_on_off_and_cap_diff(make_user):
    owner = make_user("owner@example.test", "owner")
    other = make_user("second@example.test", "owner")  # stored language is Italian, mail is not
    assert other.language == "it"
    shop = ShopSettings.objects.get(pk=1)
    svc.update_payments(
        actor=owner,
        loaded_at=shop.payments_updated_at,
        data=_data(option_c_enabled=False, cod_caps="50100"),
    )
    context = NotificationOutbox.objects.get().context
    assert context["title"].endswith("payment settings changed")
    assert "Pay later: on -> off" in context["message"]
    assert "Cash on delivery CAPs: added 50100" in context["message"]


def test_tax_free_changes_are_labelled_and_the_operators_joined(make_user):
    owner = make_user("owner@example.test", "owner")
    make_user("second@example.test", "owner")
    shop = ShopSettings.objects.get(pk=1)
    svc.update_payments(
        actor=owner,
        loaded_at=shop.payments_updated_at,
        data=_data(tax_free_min=Decimal("90.00"), tax_free_operators="Planet\nAcme"),
    )
    message = NotificationOutbox.objects.get().context["message"]
    assert "Tax Free minimum sale (€): 70.01 -> 90.00" in message
    assert "Tax Free operators: Global Blue, Planet -> Planet, Acme" in message
