from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.template import Context, Template
from django.utils import translation

from apps.core.templatetags.shop_format import money, tr


@pytest.mark.parametrize(
    ("value", "lang", "expected"),
    [
        (Decimal("1240"), "it", "€1,240.00"),  # English in every language
        (Decimal("1240"), "en", "€1,240.00"),
        ("49.9", "it", "€49.90"),
        (5, "en", "€5.00"),
        (Decimal("1234567.895"), "it", "€1,234,567.90"),  # half up
        (Decimal("0"), "it", "€0.00"),
        (Decimal("-3.5"), "it", "-€3.50"),
        (None, "it", ""),
        ("", "en", ""),
    ],
)
def test_money(value, lang, expected):
    assert money(value, lang) == expected


def test_money_is_english_in_every_language_and_refuses_float():
    with translation.override("en"):
        assert money(Decimal("2")) == "€2.00"
    with translation.override("it"):
        assert money(Decimal("2")) == "€2.00"
    with pytest.raises(TypeError):
        money(1.5)


def test_tr_falls_back_to_italian():
    obj = SimpleNamespace(name_it="Rosa", name_en="", short_it="Bella", short_en="Pretty")
    assert tr(obj, "name", "en") == "Rosa"
    assert tr(obj, "short", "en") == "Pretty"
    assert tr(obj, "short", "it") == "Bella"
    assert tr(obj, "short", "de") == "Bella"
    assert tr(obj, "missing", "en") == ""


def test_filters_work_in_templates():
    tpl = Template("{% load shop_format %}{{ p|tr:'name' }} {{ x|money }} {{ x|money:'en' }}")
    with translation.override("it"):
        out = tpl.render(Context({"p": SimpleNamespace(name_it="Rosa", name_en="Rose"), "x": 3}))
    assert out == "Rosa €3.00 €3.00"
