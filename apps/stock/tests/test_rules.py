from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.stock import rules

D = Decimal


@pytest.mark.django_db
def test_edit_window_boundaries(owner, staff, make_user):
    other = make_user("other@example.test", "staff")
    created = timezone.now()
    almost = created + timedelta(hours=24) - timedelta(seconds=1)
    exact = created + timedelta(hours=24)
    assert rules.edit_window_open(staff.pk, created, staff, almost)
    assert not rules.edit_window_open(staff.pk, created, staff, exact)
    assert not rules.edit_window_open(staff.pk, created, other, created)
    assert rules.edit_window_open(staff.pk, created, owner, created + timedelta(days=30))
    assert not rules.edit_window_open(None, created, staff, created)  # SYSTEM-made row


@pytest.mark.django_db
def test_cost_visibility_matrix(owner, staff, customer):
    created = timezone.now()
    later = created + timedelta(hours=25)
    assert rules.can_see_purchase_costs(owner.pk, created, owner, later)
    assert rules.can_see_purchase_costs(staff.pk, created, staff, created)
    assert not rules.can_see_purchase_costs(staff.pk, created, staff, later)
    assert not rules.can_see_purchase_costs(owner.pk, created, staff, created)  # owner's row
    assert not rules.can_see_purchase_costs(staff.pk, created, customer, created)
    assert not rules.can_see_purchase_costs(staff.pk, created, None, created)


def test_window_hours_come_from_settings(settings, db, staff):
    settings.STOCK_PURCHASE_EDIT_HOURS = 1
    created = timezone.now()
    assert not rules.edit_window_open(staff.pk, created, staff, created + timedelta(hours=1))


def test_margin_pct():
    assert rules.margin_pct(D("25.00"), D("10.00")) == D("60.0")
    assert rules.margin_pct(D("25.00"), D("12.00")) == D("52.0")
    assert rules.margin_pct(D("3.00"), D("1.00")) == D("66.7")  # half up
    assert rules.margin_pct(None, D("1")) is None
    assert rules.margin_pct(D("0"), D("1")) is None
    assert rules.margin_pct(D("5"), None) is None


def test_suggested_price_keeps_margin():
    assert rules.suggested_price(D("25.00"), D("10.00"), D("12.00")) == D("30.00")
    assert rules.suggested_price(D("9.99"), D("3.00"), D("3.50")) == D("11.66")
    assert rules.suggested_price(D("25.00"), D("12.00"), D("10.00")) is None  # cheaper
    assert rules.suggested_price(D("25.00"), D("10.00"), D("10.00")) is None
    assert rules.suggested_price(D("25.00"), D("0"), D("5.00")) is None  # old cost 0
    assert rules.suggested_price(None, D("10"), D("12")) is None


@pytest.mark.parametrize(
    ("old", "new", "jump"),
    [
        ("10.00", "11.00", True),  # exactly 10 %
        ("10.00", "10.99", False),
        ("10.00", "9.00", False),
        ("0.00", "5.00", True),  # shown as a dash
        ("0.00", "0.00", False),
        ("10.00", "0.00", False),
    ],
)
def test_is_rate_jump(old, new, jump):
    assert rules.is_rate_jump(D(old), D(new), 10) is jump


@pytest.mark.parametrize(
    ("available", "threshold", "ever", "state"),
    [
        (5, 3, False, "never"),
        (0, 3, False, "never"),  # never beats out
        (0, 3, True, "out"),
        (-1, 0, True, "out"),
        (3, 3, True, "low"),
        (4, 3, True, "ok"),
        (1, 0, True, "ok"),  # threshold 0: sold out only
    ],
)
def test_stock_state(available, threshold, ever, state):
    assert rules.stock_state(available, threshold, ever) == state
