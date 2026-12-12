"""T14 history filter + query count; selectors never write."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.shop import selectors
from apps.shop.models import ShopSettings
from apps.shop.services import settings as svc

pytestmark = pytest.mark.django_db


def test_get_settings_is_a_plain_get(shop, django_assert_num_queries):
    with django_assert_num_queries(1):
        assert selectors.get_settings().pk == 1
    ShopSettings.objects.all().delete()
    with pytest.raises(ShopSettings.DoesNotExist):
        selectors.get_settings()
    assert not ShopSettings.objects.exists()  # a read never creates the row


def test_unknown_section(shop):
    with pytest.raises(ValueError):
        selectors.warnings_for("nope")
    with pytest.raises(ValueError):
        selectors.settings_history("nope")


def test_t14_history_filters_by_section_and_has_fixed_query_count(shop, owner, payments_input):
    row = svc.update_payments(
        actor=owner, loaded_at=shop.payments_updated_at, data=payments_input(deposit_pct=35)
    )
    svc.update_shop_info(actor=owner, loaded_at=shop.shop_info_updated_at, shop_name="Renamed")
    for n in range(36, 40):
        row = svc.update_payments(
            actor=owner, loaded_at=row.payments_updated_at, data=payments_input(deposit_pct=n)
        )
    pay = list(selectors.settings_history("payments"))
    assert len(pay) == 5 and pay[0].data["changes"]["deposit_pct"] == [38, 39]
    assert len(list(selectors.settings_history("shop"))) == 1
    assert list(selectors.settings_history("shipping")) == []
    with CaptureQueriesContext(connection) as ctx:
        for entry in selectors.settings_history("payments"):
            _ = entry.actor.pk
    assert len(ctx) == 1


def test_warnings_query_count_is_fixed(shop, django_assert_max_num_queries):
    with django_assert_max_num_queries(6):
        selectors.warnings_for("payments")
