"""Option gating (F4, A6, D1): a table over level x delivery x CAP lists x flags x limit."""

from dataclasses import replace
from decimal import Decimal

import pytest

from apps.orders import rules
from apps.orders.rules import Allowed, Denied, allowed_options
from apps.orders.tests.pricing_helpers import SETTINGS

D = Decimal
BOTH = "50100"  # in express and cod lists
EXPRESS_ONLY = "50121"
COD_ONLY = "50019"


def verdicts(level, delivery, cap, total="50.00", **over):
    s = replace(SETTINGS, **over)
    return {
        k: (v.reason if isinstance(v, Denied) else "ok")
        for k, v in allowed_options(level, delivery, cap, s, D(total)).items()
    }


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("guest", {"A": "ok", "B": rules.NEEDS_ACCOUNT, "C": rules.NEEDS_VERIFIED}),
        ("registered", {"A": "ok", "B": "ok", "C": rules.NEEDS_VERIFIED}),
        ("verified", {"A": "ok", "B": "ok", "C": "ok"}),
        ("nonsense", {"A": "ok", "B": rules.NEEDS_ACCOUNT, "C": rules.NEEDS_VERIFIED}),
    ],
)
def test_levels_at_pickup(level, expected):
    assert verdicts(level, "pickup", "") == expected


@pytest.mark.parametrize(
    ("delivery", "cap", "b_c"),
    [
        ("pickup", "", "ok"),
        ("pickup", "99999", "ok"),
        ("express", BOTH, "ok"),
        ("express", EXPRESS_ONLY, rules.CAP_NOT_COVERED),
        ("express", COD_ONLY, rules.CAP_NOT_COVERED),
        ("express", "", rules.CAP_NOT_COVERED),
        ("standard", BOTH, rules.NEEDS_PICKUP_OR_EXPRESS),
        ("standard", COD_ONLY, rules.NEEDS_PICKUP_OR_EXPRESS),
    ],
)
def test_b_and_c_need_pickup_or_express_in_both_lists(delivery, cap, b_c):
    got = verdicts("verified", delivery, cap)
    assert got["A"] == "ok" and got["B"] == b_c and got["C"] == b_c


def test_empty_lists_mean_not_allowed_for_express_but_pickup_still_works():
    empty = {"express_caps": frozenset(), "cod_caps": frozenset()}
    assert verdicts("verified", "express", BOTH, **empty)["B"] == rules.CAP_NOT_COVERED
    assert verdicts("verified", "express", BOTH, cod_caps=frozenset())["C"] == rules.CAP_NOT_COVERED
    assert verdicts("verified", "express", BOTH, express_caps=frozenset())["B"] == (
        rules.CAP_NOT_COVERED
    )
    assert verdicts("verified", "pickup", "", **empty)["B"] == "ok"


@pytest.mark.parametrize(
    ("total", "c"),
    [("149.99", "ok"), ("150.00", "ok"), ("150.01", rules.OVER_LIMIT)],
)
def test_pay_later_limit_edge_applies_to_c_only(total, c):
    got = verdicts("verified", "pickup", "", total)
    assert got["C"] == c and got["A"] == got["B"] == "ok"


@pytest.mark.parametrize("option", ["A", "B", "C"])
def test_each_option_needs_its_switch(option):
    flag = f"option_{option.lower()}_enabled"
    got = verdicts("verified", "pickup", "", **{flag: False})
    assert got[option] == rules.DISABLED
    assert all(v == "ok" for k, v in got.items() if k != option)


def test_verdict_types():
    out = allowed_options("guest", "pickup", "", SETTINGS, D("10"))
    assert isinstance(out["A"], Allowed) and isinstance(out["B"], Denied)


def test_every_reason_code_has_a_message():
    codes = {
        rules.DISABLED, rules.NEEDS_ACCOUNT, rules.NEEDS_VERIFIED,
        rules.NEEDS_PICKUP_OR_EXPRESS, rules.CAP_NOT_COVERED, rules.OVER_LIMIT,
    }  # fmt: skip
    assert codes == set(rules.OPTION_REASONS)
