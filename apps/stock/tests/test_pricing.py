from decimal import Decimal

import pytest

from apps.audit.models import ActivityLog
from apps.catalogue.models import Variant
from apps.stock.errors import PermissionDeniedError, StaleEditError, ValidationFailed
from apps.stock.services.pricing import apply_suggested_price

pytestmark = pytest.mark.django_db

D = Decimal


def test_owner_sets_the_price_and_catalogue_logs_it(owner, variant):
    v = apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=D("10.00"))
    assert v.price == D("30.00")
    assert Variant.objects.get(pk=variant.pk).price == D("30.00")
    row = ActivityLog.objects.get(action="catalogue.price_changed", data__new="30.00")
    assert row.data["old"] == "10.00" and row.data["new"] == "30.00"
    assert row.actor == owner


@pytest.mark.parametrize("who", ["staff", "customer", None])
def test_non_owners_are_refused_directly(request, who, variant):
    actor = request.getfixturevalue(who) if who else None
    with pytest.raises(PermissionDeniedError):
        apply_suggested_price(variant.pk, actor=actor, price=D("30.00"), expected_price=D("10.00"))
    assert Variant.objects.get(pk=variant.pk).price == D("10.00")


def test_demoted_owner_is_refused_after_the_lock(owner, variant):
    from apps.accounts.models import User

    User.objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
    with pytest.raises(PermissionDeniedError):
        apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=D("10.00"))
    assert Variant.objects.get(pk=variant.pk).price == D("10.00")


def test_stale_expected_price_is_409_and_a_repeat_is_stale(owner, variant):
    with pytest.raises(StaleEditError):
        apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=D("9.00"))
    apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=D("10.00"))
    with pytest.raises(StaleEditError):  # the same POST again
        apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=D("10.00"))
    assert (
        ActivityLog.objects.filter(action="catalogue.price_changed", data__new="30.00").count() == 1
    )


def test_expected_none_matches_only_a_variant_without_a_price(owner, variant):
    with pytest.raises(StaleEditError):
        apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=None)
    Variant.objects.filter(pk=variant.pk).update(price=None, active=False)
    apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=None)
    assert Variant.objects.get(pk=variant.pk).price == D("30.00")


def test_zero_negative_and_too_large_prices_are_422(owner, variant):
    for bad in (D("0"), D("-1"), D("100000000")):
        with pytest.raises(ValidationFailed) as exc:
            apply_suggested_price(variant.pk, actor=owner, price=bad, expected_price=D("10.00"))
        assert "price" in exc.value.errors
    assert Variant.objects.get(pk=variant.pk).price == D("10.00")


def test_float_price_is_a_type_error(owner, variant):
    with pytest.raises(TypeError):
        apply_suggested_price(variant.pk, actor=owner, price=30.0, expected_price=D("10.00"))  # type: ignore[arg-type]


def test_compare_at_conflict_is_422_with_a_price_message(owner, variant):
    Variant.objects.filter(pk=variant.pk).update(compare_at_price=D("20.00"))
    with pytest.raises(ValidationFailed) as exc:
        apply_suggested_price(variant.pk, actor=owner, price=D("30.00"), expected_price=D("10.00"))
    assert "price" in exc.value.errors and "product page" in exc.value.errors["price"][0]
    assert Variant.objects.get(pk=variant.pk).price == D("10.00")
