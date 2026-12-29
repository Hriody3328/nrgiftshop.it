"""Unit tests of the catalogue portal forms (parse + validate only; services own the rules)."""

from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import QueryDict

from apps.catalogue.models import ProductOption as Option
from apps.portal.catalogue.forms.products import (
    AltForm,
    BulkPriceForm,
    ImageForm,
    MoneyField,
    OptionForm,
    PreviewForm,
    ProductFilterForm,
    ProductForm,
    ValueForm,
    VariantForm,
    add_service_errors,
    parse_ids,
)
from apps.portal.catalogue.forms.taxonomy import TermForm

from .catalogue_fixtures import *  # noqa: F403

pytestmark = pytest.mark.django_db


def product_data(category, **over):
    data = {"name_it": "Rosa rossa", "category": category.pk, "returnable": "1"}
    data.update(over)
    return data


# ---------- MoneyField ----------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("49,90", Decimal("49.90")),
        ("49.90", Decimal("49.90")),
        ("1.240,50", Decimal("1240.50")),
        ("  12 ", Decimal("12")),
        ("", None),
        ("   ", None),
    ],
)
def test_money_field_accepts_formats(text, expected):
    assert MoneyField(required=False).clean(text) == expected


@pytest.mark.parametrize("text", ["abc", "12,5,5", "99999999999999", "1,2,3", "NaN"])
def test_money_field_rejects_junk(text):
    from django import forms

    with pytest.raises(forms.ValidationError):
        MoneyField(required=False).clean(text)


def test_money_field_renders_decimal_with_a_point():
    assert MoneyField().prepare_value(Decimal("5.5")) == "5.50"


# ---------- ProductForm ----------


def test_product_form_owner_has_price_fields(category):
    form = ProductForm(product_data(category, price="12,50"), owner=True)
    assert form.is_valid(), form.errors
    assert form.price_changes() == {"price": Decimal("12.50"), "compare_at_price": None}


def test_product_form_staff_has_no_price_fields(category):
    """A crafted POST with a price must not reach the service for staff."""
    form = ProductForm(product_data(category, price="1,00", compare_at_price="2,00"), owner=False)
    assert form.is_valid(), form.errors
    assert "price" not in form.fields
    assert form.price_changes() == {}
    assert "price" not in form.create_kwargs() or form.create_kwargs()["price"] is None


def test_product_form_requires_name_and_category(category):
    form = ProductForm({"returnable": "1"}, owner=True)
    assert not form.is_valid()
    assert {"name_it", "category"} <= set(form.errors)


def test_product_form_requires_returnable_choice(category):
    form = ProductForm({"name_it": "X", "category": category.pk}, owner=True)
    assert not form.is_valid()
    assert "returnable" in form.errors


def test_product_form_returnable_is_boolean(category):
    form = ProductForm(product_data(category, returnable="0"), owner=True)
    assert form.is_valid()
    assert form.cleaned_data["returnable"] is False


def test_product_form_name_length_limit(category):
    form = ProductForm(product_data(category, name_it="x" * 161), owner=True)
    assert not form.is_valid()
    assert "name_it" in form.errors


def test_product_form_unknown_category_rejected():
    form = ProductForm({"name_it": "X", "category": 999999, "returnable": "1"}, owner=True)
    assert not form.is_valid()
    assert "category" in form.errors


def test_product_form_negative_weight_rejected(category):
    form = ProductForm(product_data(category, weight_g="-1"), owner=True)
    assert not form.is_valid()
    assert "weight_g" in form.errors


def test_product_form_bad_price_rejected(category):
    form = ProductForm(product_data(category, price="abc"), owner=True)
    assert not form.is_valid()
    assert "price" in form.errors


def test_product_form_multi_variant_drops_sku_weight_price(category):
    form = ProductForm(product_data(category), owner=True, single_variant=False)
    assert not {"sku", "weight_g", "price", "compare_at_price"} & set(form.fields)
    assert form.is_valid(), form.errors
    assert form.variant_changes() == {}


def test_product_form_slug_fields_owner_edit_only(category):
    assert "slug_it" in ProductForm(owner=True, editing=True).fields
    assert "slug_it" not in ProductForm(owner=False, editing=True).fields
    assert "slug_it" not in ProductForm(owner=True, editing=False).fields


def test_product_form_blank_slug_is_left_alone(category):
    form = ProductForm(
        product_data(category, loaded_at="2026-01-01T00:00:00+00:00", slug_it="", slug_en="nuovo"),
        owner=True,
        editing=True,
    )
    assert form.is_valid(), form.errors
    changes = form.product_changes()
    assert "slug_it" not in changes
    assert changes["slug_en"] == "nuovo"


def test_loaded_at_required_when_editing(category):
    form = ProductForm(product_data(category), owner=True, editing=True)
    assert not form.is_valid()
    assert "loaded_at" in form.errors


@pytest.mark.parametrize("raw", ["garbage", "2026-01-01T00:00:00"])  # bad / naive
def test_loaded_at_rejects_bad_values(category, raw):
    form = ProductForm(product_data(category, loaded_at=raw), owner=True, editing=True)
    assert not form.is_valid()
    assert "loaded_at" in form.errors


def test_loaded_at_parsed_to_aware_datetime(category):
    form = ProductForm(
        product_data(category, loaded_at="2026-01-01T10:00:00+00:00"), owner=True, editing=True
    )
    assert form.is_valid(), form.errors
    assert form.cleaned_data["loaded_at"].tzinfo is not None


@pytest.mark.parametrize("raw", ["abc", "-1", "1234567890", "1 2"])
def test_variant_id_rejects_junk(category, raw):
    form = ProductForm(product_data(category, variant_id=raw), owner=True)
    assert not form.is_valid()
    assert "variant_id" in form.errors


def test_variant_loaded_at_rejects_naive(category):
    form = ProductForm(product_data(category, variant_loaded_at="2026-01-01T00:00:00"), owner=True)
    assert not form.is_valid()
    assert "variant_loaded_at" in form.errors


def test_initial_for_round_trip(make_product, category):
    product = make_product("Tulipano", price=Decimal("7.00"))
    default = product.variants.get(is_default=True)
    initial = ProductForm.initial_for(product, default, single_variant=True)
    assert initial["name_it"] == "Tulipano"
    assert initial["price"] == Decimal("7.00")
    assert initial["returnable"] in ("0", "1")
    assert initial["variant_id"] == default.pk
    form = ProductForm(initial=initial, owner=True, editing=True)
    assert form["price"].value() == Decimal("7.00") or form["price"].value() == "7.00"


def test_create_kwargs_shape(category, occasion):
    form = ProductForm(
        product_data(category, occasions=[occasion.pk], sku="AB-1", weight_g="120", price="9,90"),
        owner=True,
    )
    assert form.is_valid(), form.errors
    kw = form.create_kwargs()
    assert kw["name_it"] == "Rosa rossa"
    assert kw["category"] == category
    assert kw["occasions"] == [occasion]
    assert (kw["sku"], kw["weight_g"], kw["price"]) == ("AB-1", 120, Decimal("9.90"))


# ---------- PreviewForm ----------


def test_preview_form_all_optional():
    form = PreviewForm({})
    assert form.is_valid(), form.errors


def test_preview_form_bad_price_invalid():
    assert not PreviewForm({"price": "x"}).is_valid()


# ---------- VariantForm ----------


@pytest.fixture
def product_with_option(make_product):
    product = make_product("Candela")
    option = Option.objects.create(product=product, position=1, name_it="Colore")
    option.values.create(value_it="Rosso")
    option.values.create(value_it="Blu")
    return product


def test_variant_form_has_value_field_per_option(product_with_option):
    form = VariantForm(product=product_with_option, owner=True)
    assert form.option_fields == ["value1"]
    assert "value2" not in form.fields


def test_variant_form_requires_option_value(product_with_option):
    form = VariantForm({}, product=product_with_option, owner=True)
    assert not form.is_valid()
    assert "value1" in form.errors


def test_variant_form_value_of_other_option_rejected(product_with_option, make_product):
    other = make_product("Altro")
    foreign = Option.objects.create(product=other, position=1, name_it="Taglia").values.create(
        value_it="XL"
    )
    form = VariantForm({"value1": foreign.pk}, product=product_with_option, owner=True)
    assert not form.is_valid()
    assert "value1" in form.errors


def test_variant_form_image_of_other_product_rejected(
    product_with_option, make_product, owner, make_upload
):
    from apps.catalogue.services import images

    other = make_product("Altro")
    foreign = images.add_product_image(other, make_upload(), actor=owner)
    value = product_with_option.options.first().values.first()
    form = VariantForm(
        {"value1": value.pk, "image": foreign.pk}, product=product_with_option, owner=True
    )
    assert not form.is_valid()
    assert "image" in form.errors


def test_variant_form_kwargs_and_defaults(product_with_option):
    value = product_with_option.options.first().values.first()
    form = VariantForm(
        {"value1": value.pk, "price": "5,00", "weight_g": ""},
        product=product_with_option,
        owner=True,
    )
    assert form.is_valid(), form.errors
    kw = form.variant_kwargs()
    assert kw["value1"] == value
    assert kw["weight_g"] == 0
    assert kw["low_stock_threshold"] == 3  # default when left empty
    assert kw["price"] == Decimal("5.00")
    assert "sku" not in kw


def test_variant_form_zero_threshold_is_kept(product_with_option):
    value = product_with_option.options.first().values.first()
    form = VariantForm(
        {"value1": value.pk, "low_stock_threshold": "0"}, product=product_with_option, owner=False
    )
    assert form.is_valid(), form.errors
    assert form.variant_kwargs()["low_stock_threshold"] == 0
    assert "price" not in form.fields  # staff: no price field


@pytest.mark.parametrize(
    ("field", "value"),
    [("weight_g", "-5"), ("low_stock_threshold", "100001"), ("sku", "x" * 33)],
)
def test_variant_form_range_limits(product_with_option, field, value):
    value1 = product_with_option.options.first().values.first()
    form = VariantForm({"value1": value1.pk, field: value}, product=product_with_option, owner=True)
    assert not form.is_valid()
    assert field in form.errors


# ---------- Option / value / image / alt forms ----------


def test_option_form_parses_pairs_commas_and_lines():
    form = OptionForm({"name_it": "Colore", "values": "Rosso=Red, Blu\nVerde=Green,, "})
    assert form.is_valid(), form.errors
    assert form.value_pairs() == [("Rosso", "Red"), ("Blu", ""), ("Verde", "Green")]


def test_option_form_value_too_long():
    form = OptionForm({"name_it": "Colore", "values": "x" * 61})
    assert not form.is_valid()
    assert "values" in form.errors


def test_option_form_english_value_too_long():
    form = OptionForm({"name_it": "Colore", "values": "Rosso=" + "y" * 61})
    assert not form.is_valid()


def test_option_form_requires_name_and_values():
    form = OptionForm({})
    assert not form.is_valid()
    assert {"name_it", "values"} <= set(form.errors)


def test_value_form_limits():
    assert ValueForm({"value_it": "Rosso"}).is_valid()
    assert not ValueForm({"value_it": ""}).is_valid()
    assert not ValueForm({"value_it": "x" * 61}).is_valid()


def test_image_form_requires_file():
    assert not ImageForm({}, {}).is_valid()
    upload = SimpleUploadedFile("a.png", b"123", content_type="image/png")
    assert ImageForm({}, {"image": upload}).is_valid()


def test_alt_form_limit():
    assert AltForm({"alt_it": "ok"}).is_valid()
    assert not AltForm({"alt_it": "x" * 201}).is_valid()


# ---------- ProductFilterForm ----------


def test_filter_form_ignores_bad_values():
    form = ProductFilterForm({"q": "rosa", "cat": "abc", "status": "bogus", "sort": "evil"})
    values = form.values()
    assert values["q"] == "rosa"
    assert "cat" not in values
    assert "status" not in values
    assert values["sort"] == "name"
    assert form.has_filters()


def test_filter_form_empty_has_no_filters():
    form = ProductFilterForm({})
    assert not form.has_filters()
    assert form.selector_kwargs() == {"q": "", "category": None, "status": "", "tag": ""}


def test_filter_form_zero_category_ignored():
    assert "cat" not in ProductFilterForm({"cat": "0"}).values()


# ---------- parse_ids ----------


def test_parse_ids_mixed_and_dedup():
    assert parse_ids(["1,2", "2", " 3 ,, 4"], limit=10) == [1, 2, 3, 4]


@pytest.mark.parametrize("raw", [["a"], ["1,x"], ["-1"], ["1234567890"], ["1.5"]])
def test_parse_ids_rejects_junk(raw):
    with pytest.raises(ValueError):
        parse_ids(raw, limit=10)


def test_parse_ids_limit():
    with pytest.raises(OverflowError):
        parse_ids(["1,2,3"], limit=2)
    assert parse_ids(["1,1,1"], limit=1) == [1]  # duplicates do not count twice


def test_parse_ids_empty():
    assert parse_ids([], limit=5) == []
    assert parse_ids([""], limit=5) == []


# ---------- BulkPriceForm ----------


@pytest.mark.parametrize("mode", ["set", "pct", "amount"])
def test_bulk_form_modes(mode):
    form = BulkPriceForm({"mode": mode, "value": "10"})
    assert form.is_valid(), form.errors
    assert form.cleaned_data["value"] == Decimal("10")


def test_bulk_form_unknown_mode_and_missing_value():
    form = BulkPriceForm({"mode": "double"})
    assert not form.is_valid()
    assert {"mode", "value"} <= set(form.errors)


# ---------- TermForm ----------


def test_term_form_category_has_image_and_active():
    form = TermForm(kind="category")
    assert {"image", "clear_image", "active"} <= set(form.fields)
    assert form.initial["active"] is True


def test_term_form_recipient_has_no_image_or_active():
    form = TermForm(kind="recipient")
    assert not {"image", "clear_image", "active"} & set(form.fields)


def test_term_form_occasion_has_image_not_active():
    form = TermForm(kind="occasion")
    assert "image" in form.fields
    assert "active" not in form.fields


def test_term_form_validates_name_and_slug():
    assert not TermForm({}, kind="recipient").is_valid()
    assert not TermForm({"name_it": "x" * 81}, kind="recipient").is_valid()
    assert not TermForm({"name_it": "Ok", "slug": "bad slug!"}, kind="recipient").is_valid()
    assert TermForm({"name_it": "Ok", "slug": "bel-slug"}, kind="recipient").is_valid()


def test_term_form_edit_prefills(category):
    form = TermForm(kind="category", term=category)
    assert form.initial["name_it"] == "Fiori"
    assert form.initial["slug"] == "fiori"


# ---------- add_service_errors ----------


def test_add_service_errors_maps_to_fields_and_top():
    form = BulkPriceForm({"mode": "set", "value": "1"})
    form.is_valid()
    add_service_errors(form, {"value": ["Too big."], "other": ["General."]}, [])
    assert form.errors["value"] == ["Too big."]
    assert form.non_field_errors() == ["General."]


def test_add_service_errors_fallback_when_no_errors():
    form = BulkPriceForm({"mode": "set", "value": "1"})
    form.is_valid()
    add_service_errors(form, {}, ["Something went wrong."])
    assert len(form.non_field_errors()) == 1  # text is translated, so only count it


def test_money_field_keeps_sign_for_bulk_amount_mode():
    """The field itself allows a minus (bulk 'change by amount'); the service refuses price <= 0."""
    assert MoneyField(required=False).clean("-3") == Decimal("-3.00")


def test_negative_price_is_refused_by_the_service(owner_client, category):
    from django.urls import reverse

    response = owner_client.post(
        reverse("portal:product_new"),
        {"name_it": "Negativo", "category": category.pk, "returnable": "1", "price": "-5,00"},
    )
    assert response.status_code in (200, 422)  # form shown again with an error, nothing saved
    from apps.catalogue.models import Product

    assert not Product.objects.filter(name_it="Negativo").exists()


def test_option_form_takes_one_row_per_value():
    """The dialog's rows: a comma stays part of the value, empty rows are skipped."""
    form = OptionForm(
        QueryDict("name_it=Colore&value_it=Rosso,+scuro&value_en=Dark+red&value_it=&value_en=")
    )
    assert form.is_valid() and form.value_pairs() == [("Rosso, scuro", "Dark red")]
    no_italian = OptionForm(QueryDict("name_it=Colore&value_it=&value_en=Red"))
    assert not no_italian.is_valid() and "values" in no_italian.errors
    assert not OptionForm(QueryDict("name_it=C&value_it=" + "x" * 61)).is_valid()
