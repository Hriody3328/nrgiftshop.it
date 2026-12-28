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


# ---- the "Sale" prices of the purchase form (owner 2026-12-20) ----------------------------------


def _sale(variant, price, expected="10.00"):
    from apps.stock.services.pricing import SalePrice

    return SalePrice(variant.pk, D(price), None if expected is None else D(expected))


def test_apply_sale_prices_sets_skips_and_reports(owner, variant, variant2):
    from apps.stock.services.pricing import apply_sale_prices

    Variant.objects.filter(pk=variant2.pk).update(price=D("11.00"))  # moved since the form
    result = apply_sale_prices(
        [_sale(variant, "12.00"), _sale(variant2, "13.00")],
        actor=owner,
        purchase_id=7,
        purchase_number="ACQ-2026-000007",
    )
    assert result.changed == [variant.pk] and result.stale == [variant2.pk]
    assert Variant.objects.get(pk=variant.pk).price == D("12.00")
    assert Variant.objects.get(pk=variant2.pk).price == D("11.00")
    again = apply_sale_prices(
        [_sale(variant, "12.00")], actor=owner, purchase_id=7, purchase_number="ACQ-2026-000007"
    )  # a replayed post
    assert again.changed == [] and again.stale == [] and not again.refused
    assert (
        ActivityLog.objects.filter(action="catalogue.price_changed", data__new="12.00").count() == 1
    )


def test_apply_sale_prices_refuses_what_the_catalogue_refuses(owner, variant):
    from apps.stock.services.pricing import apply_sale_prices

    Variant.objects.filter(pk=variant.pk).update(compare_at_price=D("12.00"))
    result = apply_sale_prices(
        [_sale(variant, "12.00")], actor=owner, purchase_id=7, purchase_number="ACQ-2026-000007"
    )
    assert result.changed == [] and variant.pk in result.refused
    assert Variant.objects.get(pk=variant.pk).price == D("10.00")


@pytest.mark.parametrize("who", ["staff", "customer", None])
def test_sale_prices_are_for_the_owner_only(request, who, variant):
    from apps.stock.services.pricing import apply_sale_prices, check_sale_prices

    actor = request.getfixturevalue(who) if who else None
    with pytest.raises(PermissionDeniedError):
        apply_sale_prices(
            [_sale(variant, "12.00")], actor=actor, purchase_id=7, purchase_number="ACQ-2026-000007"
        )
    with pytest.raises(PermissionDeniedError):
        check_sale_prices([_sale(variant, "12.00")], actor=actor)
    assert Variant.objects.get(pk=variant.pk).price == D("10.00")


def test_check_sale_prices_reads_and_never_writes(owner, variant):
    from apps.stock.services.pricing import check_sale_prices

    Variant.objects.filter(pk=variant.pk).update(compare_at_price=D("12.00"))
    assert check_sale_prices([_sale(variant, "11.00")], actor=owner) == {}
    errors = check_sale_prices([_sale(variant, "12.00"), _sale(variant, "0")], actor=owner)
    assert list(errors) == [variant.pk]
    assert Variant.objects.get(pk=variant.pk).price == D("10.00")


def test_apply_sale_prices_reports_a_gone_variant_and_goes_on(owner, variant):
    from apps.stock.services.pricing import SalePrice, apply_sale_prices

    gone = SalePrice(999999, D("5.00"), D("4.00"))
    result = apply_sale_prices(
        [gone, _sale(variant, "12.00")],
        actor=owner,
        purchase_id=7,
        purchase_number="ACQ-2026-000007",
    )
    assert 999999 in result.refused and result.changed == [variant.pk]


def test_an_owner_demoted_part_way_keeps_what_was_set_and_reports_the_rest(
    owner, variant, variant2, monkeypatch
):
    from apps.stock.services import pricing

    real = pricing.fresh_actor
    calls = {"n": 0}

    def demote_on_second(actor, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            from apps.accounts.models import User

            User.objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
        return real(actor, **kw)

    monkeypatch.setattr(pricing, "fresh_actor", demote_on_second)
    result = pricing.apply_sale_prices(
        [_sale(variant, "12.00"), _sale(variant2, "13.00")],
        actor=owner,
        purchase_id=7,
        purchase_number="ACQ-2026-000007",
    )
    assert result.changed == [variant.pk] and variant2.pk in result.refused
    assert Variant.objects.get(pk=variant.pk).price == D("12.00")
    assert Variant.objects.get(pk=variant2.pk).price == D("10.00")
