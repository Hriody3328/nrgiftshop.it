"""T06 (price rights) and T08 (price log) on `set_variant_price`, plus parse_money."""

from decimal import Decimal

import pytest

from apps.audit.models import ActivityLog
from apps.catalogue.errors import PermissionDeniedError, ValidationFailed
from apps.catalogue.models import Variant
from apps.catalogue.services import prices
from apps.catalogue.services._common import SYSTEM
from apps.catalogue.services.prices import FROM_PRODUCT

pytestmark = pytest.mark.django_db


def test_staff_and_none_cannot_set_price(staff, customer, make_product):
    variant = make_product().variants.get()
    for actor in (staff, customer, None):
        with pytest.raises(PermissionDeniedError):
            prices.set_variant_price(variant, "99", None, actor=actor, source=FROM_PRODUCT)
    assert Variant.objects.get(pk=variant.pk).price == Decimal("10.00")


def test_owner_and_system_can_and_old_new_is_logged(owner, make_product):
    variant = make_product().variants.get()
    prices.set_variant_price(variant, "12.5", "15", actor=owner, source=FROM_PRODUCT)
    prices.set_variant_price(variant, "13", None, actor=SYSTEM, source=FROM_PRODUCT, bulk=True)
    rows = list(ActivityLog.objects.filter(action="catalogue.price_changed").order_by("id"))
    assert rows[-2].data == {
        "variant_id": variant.pk,
        "sku": variant.sku,
        "old": "10.00",
        "new": "12.50",
        "compare_at_old": None,
        "compare_at_new": "15.00",
        "bulk": False,
        "source": {"kind": "product", "ref_id": None, "ref": ""},
    }
    assert rows[-1].data["old"] == "12.50" and rows[-1].data["bulk"] is True
    assert rows[-1].actor_id is None and rows[-2].actor_id == owner.pk
    assert not hasattr(variant, "password")  # no PII keys in data
    assert variant.price == Decimal("13.00")  # caller's instance is refreshed


def test_unchanged_price_writes_no_log(owner, make_product):
    variant = make_product().variants.get()
    before = ActivityLog.objects.count()
    prices.set_variant_price(variant, "10.00", None, actor=owner, source=FROM_PRODUCT)
    assert ActivityLog.objects.count() == before


def test_float_is_refused(owner, make_product):
    variant = make_product().variants.get()
    with pytest.raises(TypeError):
        prices.set_variant_price(variant, 12.5, None, actor=owner, source=FROM_PRODUCT)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("49,90", "49.90"), ("49.90", "49.90"), ("1.240,50", "1240.50"), (" € 5 ", "5.00")],
)
def test_parse_money(text, expected):
    assert prices.parse_money(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "abc", "NaN", "1e999999"])
def test_parse_money_rejects_garbage(text):
    with pytest.raises((ValidationFailed, ArithmeticError)):
        prices.parse_money(text)


@pytest.mark.parametrize("text", ["1.240", "0.500", "49.900", "1,240", "12,500"])
def test_one_mark_with_three_digits_is_ambiguous(text):
    """1240 to one reader, 1.24 to another: refused, the message asks for a decimal point."""
    with pytest.raises(ValidationFailed) as caught:
        prices.parse_money(text)
    assert "point" in caught.value.errors["price"][0]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,240.50", "1240.50"),
        ("1,240,500", "1240500.00"),
        ("49,90", "49.90"),
        ("€ 12", "12.00"),
        ("1240", "1240.00"),
    ],
)
def test_english_and_italian_typing_both_parse(text, expected):
    assert prices.parse_money(text) == Decimal(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("49.90", "49.90"), ("1.240,50", "1240.50"), ("1.240,5", "1240.50"), ("12.5", "12.50")],
)
def test_other_dot_and_comma_forms_still_parse(text, expected):
    assert prices.parse_money(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["1e30", "1e8", "100000000", "9" * 30, "1E+400"])
def test_oversize_amounts_are_a_validation_error_not_a_500(text):
    with pytest.raises(ValidationFailed):
        prices.parse_money(text)


def test_largest_storable_amount_is_accepted():
    assert prices.parse_money("99999999,99") == Decimal("99999999.99")


@pytest.mark.parametrize(
    "text",
    ["99999999.995", "100000000", "1" + "0" * 40, "+1,240", "-1.240", "1.2,3", "12,34.56", "1e3"],
)
def test_parse_money_refuses_overflow_signed_ambiguity_and_bad_groups(text):
    """Review finding M2: nothing that would overflow numeric(10,2) or be read two ways."""
    with pytest.raises(ValidationFailed):
        prices.parse_money(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("99999999.99", "99999999.99"), ("+49,90", "49.90"), ("-5", "-5.00"), ("1,240.50", "1240.50")],
)
def test_parse_money_keeps_valid_amounts_and_signs(text, expected):
    assert prices.parse_money(text) == Decimal(expected)


@pytest.mark.parametrize("bad", [Decimal("123456789"), Decimal("NaN"), Decimal("Infinity")])
def test_service_refuses_amounts_that_do_not_fit(owner, make_product, bad):
    variant = make_product().variants.get()
    with pytest.raises(ValidationFailed):
        prices.set_variant_price(variant, bad, None, actor=owner, source=FROM_PRODUCT)
    assert Variant.objects.get(pk=variant.pk).price == Decimal("10.00")


def test_a_price_change_must_say_where_it_comes_from(owner, make_product):
    """plan-029 AC1: no default, so a new caller cannot forget it."""
    from apps.catalogue.services import variants

    variant = make_product().variants.get()
    with pytest.raises(TypeError):
        prices.set_variant_price(variant, "12", None, actor=owner)
    with pytest.raises(TypeError):
        variants.update_variant(variant, actor=owner, price="12")
    with pytest.raises(TypeError):
        variants.add_variant(variant.product, actor=owner)


@pytest.mark.parametrize(
    "args",
    [("other",), ("purchase",), ("purchase", 5), ("purchase", None, "ACQ-1"), ("product", 5, "X")],
)
def test_an_impossible_price_source_is_refused(args):
    with pytest.raises(ValueError):
        prices.PriceSource(*args)
