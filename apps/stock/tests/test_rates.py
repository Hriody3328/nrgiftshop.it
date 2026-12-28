from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.catalogue.models import Variant
from apps.catalogue.services.prices import FROM_PRODUCT
from apps.stock.models import LotSource
from apps.stock.selectors.rates import change_pct, rate_change, rate_jumps
from apps.stock.services.purchases import void_purchase

from .purchase_helpers import receive

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _price(v, value) -> None:
    Variant.objects.filter(pk=v.pk).update(
        price=None if value is None else D(value), active=value is not None
    )


def _two(make_lot, v, old, new, **kw):
    make_lot(v, 5, old, date(2026, 1, 1), **kw)
    make_lot(v, 5, new, date(2026, 2, 1), **kw)


def test_brd_example_10_to_12_is_plus_20_margin_60_to_52_suggest_30(variant, make_lot):
    _price(variant, "25.00")
    _two(make_lot, variant, "10.00", "12.00")
    r = rate_change(variant.pk)
    assert r is not None and r.comparable and r.jump
    assert (r.old.unit_cost, r.new.unit_cost) == (D("10.00"), D("12.00"))
    assert r.change_pct == D("20.0")
    assert (r.old.profit, r.new.profit) == (D("15.00"), D("13.00"))
    assert (r.old.margin, r.new.margin) == (D("60.0"), D("52.0"))
    assert (r.old.qty_left, r.new.qty_left) == (5, 5)
    assert r.suggested_price == D("30.00")


def test_none_with_fewer_than_two_purchase_lots(variant, make_lot):
    assert rate_change(variant.pk) is None
    make_lot(variant, 1, "5.00")
    assert rate_change(variant.pk) is None
    assert rate_change(987654) is None


def test_ten_percent_is_a_jump_and_9_99_is_not(variant, variant2, make_lot):
    _two(make_lot, variant, "10.00", "11.00")
    assert rate_change(variant.pk).jump is True
    _two(make_lot, variant2, "100.00", "109.99")
    r = rate_change(variant2.pk)
    assert r.jump is False and r.change_pct == D("10.0")  # 9.99 % rounds to 10.0 for display
    assert r.suggested_price is not None  # the cost still rose


def test_cheaper_new_lot_gives_no_suggestion_and_no_jump(variant, make_lot):
    _price(variant, "25.00")
    _two(make_lot, variant, "12.00", "10.00")
    r = rate_change(variant.pk)
    assert r.suggested_price is None and r.jump is False and r.change_pct == D("-16.7")


def test_old_cost_zero_shows_dash_and_no_suggestion(variant, make_lot):
    _price(variant, "25.00")
    _two(make_lot, variant, "0.00", "5.00")
    r = rate_change(variant.pk)
    assert r.jump is True and r.change_pct is None and r.suggested_price is None
    assert r.old.margin == D("100.0")


def test_zero_to_zero_is_no_jump(variant, make_lot):
    _two(make_lot, variant, "0.00", "0.00")
    r = rate_change(variant.pk)
    assert r.jump is False and r.change_pct is None


def test_no_price_has_no_profit_margin_or_suggestion(variant, make_lot):
    _price(variant, None)
    _two(make_lot, variant, "10.00", "12.00")
    r = rate_change(variant.pk)
    assert r.price is None and r.new.profit is None and r.new.margin is None
    assert r.suggested_price is None and r.jump is True


def test_price_below_cost_has_negative_profit(variant, make_lot):
    _price(variant, "8.00")
    _two(make_lot, variant, "10.00", "12.00")
    r = rate_change(variant.pk)
    assert r.new.profit == D("-4.00") and r.new.margin == D("-50.0")


def test_iva_modes_are_never_compared(variant, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1), vat=False)
    make_lot(variant, 5, "20.00", date(2026, 2, 1), vat=True)
    r = rate_change(variant.pk)
    assert r.comparable is False and r.old is None and r.jump is False
    assert r.change_pct is None and r.suggested_price is None
    assert r.new.cost_includes_vat is True


def test_old_is_the_previous_lot_in_the_same_iva_mode(variant, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1), vat=True)
    make_lot(variant, 5, "99.00", date(2026, 2, 1), vat=False)
    make_lot(variant, 5, "12.00", date(2026, 3, 1), vat=True)
    r = rate_change(variant.pk)
    assert r.comparable and r.old.unit_cost == D("10.00") and r.new.unit_cost == D("12.00")


def test_adjustment_lots_are_ignored(variant, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1))
    make_lot(variant, 5, "50.00", date(2026, 2, 1), source=LotSource.ADJUSTMENT)
    make_lot(variant, 5, "12.00", date(2026, 3, 1))
    r = rate_change(variant.pk)
    assert (r.old.unit_cost, r.new.unit_cost) == (D("10.00"), D("12.00"))


def test_voided_lots_are_ignored(owner, variant, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1))
    bad = receive(owner, (variant, 5, "40.00"), date=date(2026, 3, 1))
    make_lot(variant, 5, "12.00", date(2026, 2, 1))
    void_purchase(bad.pk, actor=owner, loaded_at=bad.updated_at, reason="typo")
    r = rate_change(variant.pk)
    assert (r.old.unit_cost, r.new.unit_cost) == (D("10.00"), D("12.00"))


def test_latest_is_by_received_on_then_id(variant, make_lot):
    make_lot(variant, 5, "12.00", date(2026, 2, 1))
    make_lot(variant, 5, "10.00", date(2026, 1, 1))  # entered later, but older stock
    r = rate_change(variant.pk)
    assert (r.old.unit_cost, r.new.unit_cost) == (D("10.00"), D("12.00"))
    make_lot(variant, 5, "13.00", date(2026, 2, 1))  # same date: higher id is newer
    r = rate_change(variant.pk)
    assert (r.old.unit_cost, r.new.unit_cost) == (D("12.00"), D("13.00"))


def test_qty_left_reflects_what_is_left(owner, variant, make_lot):
    from apps.stock.services.adjustments import adjust_stock

    _two(make_lot, variant, "10.00", "12.00")
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="remove",
        qty=7,
        reason="lost",
        expected_on_hand=10,
        note="lost some",
    )
    r = rate_change(variant.pk)
    assert (r.old.qty_left, r.new.qty_left) == (0, 3)


def test_change_pct_helper():
    assert change_pct(D("0"), D("5")) is None
    assert change_pct(D("3"), D("4")) == D("33.3")
    assert change_pct(D("8"), D("9")) == D("12.5")
    assert change_pct(D("0.03"), D("0.04")) == D("33.3")
    assert change_pct(D("200"), D("200.10")) == D("0.1")


# ---- rate_jumps ---------------------------------------------------------------------------------


def test_rate_jumps_lists_purchase_jumps_since_a_date(variant, variant2, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1))
    j = make_lot(variant, 5, "12.00", date(2026, 2, 1))
    make_lot(variant2, 5, "10.00", date(2026, 1, 1))
    make_lot(variant2, 5, "10.50", date(2026, 2, 1))  # +5 %: no jump
    jumps = rate_jumps(date(2026, 1, 15))
    assert [(x.variant_id, x.lot_id, x.old_cost, x.new_cost, x.change_pct) for x in jumps] == [
        (variant.pk, j.pk, D("10.00"), D("12.00"), D("20.0"))
    ]
    assert jumps[0].sku == variant.sku and jumps[0].purchase_id is not None
    assert jumps[0].name_it == "Rosa" and jumps[0].cost_includes_vat is True


def test_rate_jumps_filters_on_the_new_lots_received_on(variant, make_lot):
    make_lot(variant, 5, "10.00", date(2025, 1, 1))  # old lot is before `since`: still the base
    make_lot(variant, 5, "12.00", date(2026, 2, 1))
    assert len(rate_jumps(date(2026, 2, 1))) == 1
    assert rate_jumps(date(2026, 2, 2)) == []


def test_rate_jumps_same_iva_mode_only_and_first_lot_never_a_jump(variant, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1), vat=False)
    make_lot(variant, 5, "30.00", date(2026, 2, 1), vat=True)
    assert rate_jumps(date(2026, 1, 1)) == []


def test_rate_jumps_ignores_adjustment_and_voided(owner, variant, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1))
    make_lot(variant, 5, "30.00", date(2026, 2, 1), source=LotSource.ADJUSTMENT)
    bad = receive(owner, (variant, 5, "30.00"), date=date(2026, 3, 1))
    void_purchase(bad.pk, actor=owner, loaded_at=bad.updated_at, reason="typo")
    assert rate_jumps(date(2026, 1, 1)) == []


def test_rate_jumps_zero_to_five_is_a_dash_and_zero_to_zero_is_not(variant, variant2, make_lot):
    make_lot(variant, 5, "0.00", date(2026, 1, 1))
    make_lot(variant, 5, "5.00", date(2026, 2, 1))
    make_lot(variant2, 5, "0.00", date(2026, 1, 1))
    make_lot(variant2, 5, "0.00", date(2026, 2, 1))
    jumps = rate_jumps(date(2026, 1, 1))
    assert [(j.variant_id, j.change_pct) for j in jumps] == [(variant.pk, None)]


def test_rate_jumps_threshold_edges_and_order_and_limit(variant, variant2, make_lot):
    make_lot(variant, 5, "10.00", date(2026, 1, 1))
    make_lot(variant, 5, "11.00", date(2026, 2, 1))  # exactly +10 %
    make_lot(variant2, 5, "100.00", date(2026, 1, 1))
    make_lot(variant2, 5, "109.99", date(2026, 3, 1))  # 9.99 %
    make_lot(variant2, 5, "130.00", date(2026, 4, 1))  # +18.2 %
    jumps = rate_jumps(date(2026, 1, 1))
    assert [j.new_cost for j in jumps] == [D("130.00"), D("11.00")]  # newest first
    assert len(rate_jumps(date(2026, 1, 1), limit=1)) == 1


def test_rate_jumps_uses_a_fixed_number_of_queries(
    variant, variant2, make_lot, django_assert_max_num_queries
):
    for v in (variant, variant2):
        make_lot(v, 5, "10.00", date(2026, 1, 1))
        make_lot(v, 5, "20.00", date(2026, 2, 1))
    with django_assert_max_num_queries(1):
        assert len(rate_jumps(timezone.localdate() - timedelta(days=3650))) == 2


# ---- the suggestion never compounds -------------------------------------------------------------


def test_suggestion_after_set_price_does_not_compound(owner, variant, make_lot):
    from apps.stock.services.pricing import apply_suggested_price

    today = timezone.localdate()
    make_lot(variant, 5, "10.00", today - timedelta(days=5))
    make_lot(variant, 5, "12.00", today)
    first = rate_change(variant.pk)
    assert first.price == D("10.00") and first.suggested_price == D("12.00")
    assert first.price_changed_on is None
    apply_suggested_price(
        variant.pk, actor=owner, price=first.suggested_price, expected_price=first.price
    )
    again = rate_change(variant.pk)
    assert again.price == D("12.00")
    assert again.suggested_price is None  # never 14.40
    assert again.price_changed_on == today


def test_a_price_change_before_the_new_lot_does_not_suppress_it(owner, variant, make_lot):
    from apps.catalogue.services.prices import set_variant_price

    today = timezone.localdate()
    make_lot(variant, 5, "10.00", today - timedelta(days=5))
    set_variant_price(variant, D("11.00"), None, actor=owner, source=FROM_PRODUCT)
    make_lot(variant, 5, "12.00", today)
    r = rate_change(variant.pk)
    assert r.price_changed_on is None and r.suggested_price == D("13.20")


def test_any_price_change_after_the_new_lot_arrived_suppresses_the_suggestion(
    owner, variant, make_lot
):
    from apps.catalogue.services.prices import set_variant_price

    today = timezone.localdate()
    make_lot(variant, 5, "10.00", today - timedelta(days=5))
    make_lot(variant, 5, "12.00", today)
    set_variant_price(
        variant, D("11.00"), None, actor=owner, source=FROM_PRODUCT
    )  # edited by hand, not via the panel
    r = rate_change(variant.pk)
    assert r.suggested_price is None and r.price_changed_on == today


# ---- rate_jumps filters -------------------------------------------------------------------------


def test_rate_jumps_can_be_limited_to_one_purchase_in_sql(variant, variant2, make_lot):
    make_lot(variant, 1, "10.00", date(2026, 1, 1))
    a = make_lot(variant, 1, "20.00", date(2026, 2, 1))
    make_lot(variant2, 1, "10.00", date(2026, 1, 1))
    b = make_lot(variant2, 1, "20.00", date(2026, 2, 1))
    only_a = rate_jumps(date(2026, 1, 1), purchase_id=a.purchase_line.purchase_id)
    assert [j.variant_id for j in only_a] == [variant.pk]
    only_b = rate_jumps(date(2026, 1, 1), purchase_id=b.purchase_line.purchase_id)
    assert [j.variant_id for j in only_b] == [variant2.pk]


def test_a_jump_followed_by_a_cheaper_lot_is_not_the_latest(variant, make_lot):
    make_lot(variant, 1, "10.00", date(2026, 1, 1))
    make_lot(variant, 1, "12.00", date(2026, 2, 1))
    assert len(rate_jumps(date(2026, 1, 1), latest_only=True)) == 1
    make_lot(variant, 1, "9.00", date(2026, 3, 1))
    assert rate_jumps(date(2026, 1, 1), latest_only=True) == []
    assert len(rate_jumps(date(2026, 1, 1))) == 1  # still a fact in the history
