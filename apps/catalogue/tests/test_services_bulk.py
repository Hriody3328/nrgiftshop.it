"""T14 (service level) and T08 (bulk log): bulk activate and the signed price preview."""

from decimal import Decimal

import pytest
from django.core import signing
from django.utils import translation

from apps.audit.models import ActivityLog
from apps.catalogue.errors import (
    PermissionDeniedError,
    PriceChangedError,
    PriceTokenError,
    TooManyIdsError,
    ValidationFailed,
)
from apps.catalogue.models import Variant
from apps.catalogue.services import bulk, prices, products
from apps.catalogue.services.prices import FROM_PRODUCT

pytestmark = pytest.mark.django_db


def _price(product) -> Decimal | None:
    return Variant.objects.get(product=product).price


def test_bulk_activate_reports_skipped_with_reason(owner, make_product, photo):
    ready, no_photo = make_product("A"), make_product("B")
    photo(ready)
    # The reasons are translated: pin Italian, so a leaked language cannot change them.
    with translation.override("it"):
        result = bulk.bulk_set_active([ready.pk, no_photo.pk, 99999], True, actor=owner)
    assert result.done == [ready.pk]
    reasons = dict(result.skipped)
    assert "foto" in reasons[no_photo.pk] and reasons[99999] == "Non trovato."
    again = bulk.bulk_set_active([ready.pk], False, actor=owner)
    assert again.done == [ready.pk]


def test_bulk_limits_and_empty(owner):
    with pytest.raises(TooManyIdsError):
        bulk.bulk_set_active(list(range(1, 202)), True, actor=owner)
    with pytest.raises(ValidationFailed):
        bulk.bulk_set_active([], True, actor=owner)


@pytest.mark.parametrize(
    ("mode", "value", "expected"),
    [
        ("set", "5.555", "5.56"),
        ("pct", "10", "11.00"),
        ("pct", "-15", "8.50"),
        ("amount", "-2.50", "7.50"),
    ],
)
def test_modes_and_half_up_rounding(owner, make_product, mode, value, expected):
    product = make_product()
    preview = bulk.preview_price_change([product.pk], mode=mode, value=value, actor=owner)
    assert preview.token and str(preview.rows[0].new_price) == expected
    assert _price(product) == Decimal("10.00")  # preview writes nothing
    assert bulk.apply_price_change(preview.token, actor=owner) == 1
    assert _price(product) == Decimal(expected)


def test_half_up_on_percent(owner, make_product):
    product = make_product(price="10.05")
    preview = bulk.preview_price_change([product.pk], mode="pct", value="10", actor=owner)
    assert preview.rows[0].new_price == Decimal("11.06")  # 11.055 rounds half up


def test_result_zero_or_below_is_a_conflict_and_no_token(owner, make_product):
    a, b = make_product("A"), make_product("B", price="3.00")
    preview = bulk.preview_price_change([a.pk, b.pk], mode="amount", value="-5", actor=owner)
    assert preview.has_conflicts and preview.token is None
    assert [r.problem for r in preview.rows if r.problem]
    assert _price(a) == Decimal("10.00")


def test_compare_at_conflict_and_clear_option(owner, make_product):
    product = make_product()
    prices.set_variant_price(product.variants.get(), "10", "12", actor=owner, source=FROM_PRODUCT)
    blocked = bulk.preview_price_change([product.pk], mode="set", value="13", actor=owner)
    assert blocked.has_conflicts and blocked.token is None
    ok = bulk.preview_price_change(
        [product.pk], mode="set", value="13", clear_compare_at=True, actor=owner
    )
    bulk.apply_price_change(ok.token or "", actor=owner)
    variant = Variant.objects.get(product=product)
    assert (variant.price, variant.compare_at_price) == (Decimal("13.00"), None)


def test_apply_is_all_or_nothing_and_logged_as_bulk(owner, make_product):
    a, b = make_product("A"), make_product("B")
    preview = bulk.preview_price_change([a.pk, b.pk], mode="pct", value="10", actor=owner)
    assert bulk.apply_price_change(preview.token or "", actor=owner) == 2
    rows = ActivityLog.objects.filter(action="catalogue.price_changed", data__bulk=True)
    assert rows.count() == 2 and rows.first().data["new"] == "11.00"


def test_price_changed_after_preview_applies_nothing(owner, make_product):
    a, b = make_product("A"), make_product("B")
    preview = bulk.preview_price_change([a.pk, b.pk], mode="set", value="20", actor=owner)
    prices.set_variant_price(b.variants.get(), "10.01", None, actor=owner, source=FROM_PRODUCT)
    with pytest.raises(PriceChangedError):
        bulk.apply_price_change(preview.token or "", actor=owner)
    assert _price(a) == Decimal("10.00") and _price(b) == Decimal("10.01")


def test_expired_and_forged_tokens_refused(owner, make_product, monkeypatch):
    product = make_product()
    preview = bulk.preview_price_change([product.pk], mode="set", value="20", actor=owner)
    with pytest.raises(PriceTokenError):
        bulk.apply_price_change(preview.token + "x", actor=owner)
    monkeypatch.setattr(bulk, "TOKEN_MAX_AGE", -1)
    with pytest.raises(PriceTokenError):
        bulk.apply_price_change(preview.token or "", actor=owner)
    other_salt = signing.dumps({"v": [], "mode": "set", "value": "1", "clear": False}, salt="x")
    with pytest.raises(PriceTokenError):
        bulk.apply_price_change(other_salt, actor=owner)
    assert _price(product) == Decimal("10.00")


def test_staff_cannot_preview_or_apply(owner, staff, make_product):
    product = make_product()
    with pytest.raises(PermissionDeniedError):
        bulk.preview_price_change([product.pk], mode="set", value="1", actor=staff)
    token = bulk.preview_price_change([product.pk], mode="set", value="1", actor=owner).token
    with pytest.raises(PermissionDeniedError):
        bulk.apply_price_change(token or "", actor=staff)
    assert _price(product) == Decimal("10.00")


def test_unpriced_variants_skipped_for_percent_but_set_prices_them(owner, staff, category):
    product = products.create_product(actor=staff, category=category, name_it="T")
    pct = bulk.preview_price_change([product.pk], mode="pct", value="10", actor=owner)
    assert pct.rows == [] and pct.skipped
    setp = bulk.preview_price_change([product.pk], mode="set", value="8", actor=owner)
    bulk.apply_price_change(setp.token or "", actor=owner)
    assert _price(product) == Decimal("8.00")
    with pytest.raises(ValidationFailed):
        bulk.preview_price_change([product.pk], mode="bogus", value="1", actor=owner)
    with pytest.raises(ValidationFailed):
        bulk.preview_price_change([product.pk], mode="set", value="abc", actor=owner)


def test_new_price_that_would_overflow_the_column_is_a_problem_not_a_500(owner, make_product):
    big = make_product("Big", price=Decimal("90000000.00"))
    preview = bulk.preview_price_change([big.pk], mode="pct", value="20", actor=owner)
    assert preview.has_conflicts and preview.token is None
    assert preview.rows[0].problem == "The new price is too large."
    ok = bulk.preview_price_change([big.pk], mode="pct", value="5", actor=owner)
    assert ok.token and ok.rows[0].new_price == Decimal("94500000.00")


def test_absurd_bulk_value_is_refused(owner, make_product):
    p = make_product("A")
    for value in ("1e30", "100000000"):
        with pytest.raises(ValidationFailed):
            bulk.preview_price_change([p.pk], mode="set", value=value, actor=owner)
