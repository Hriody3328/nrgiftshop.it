"""Live fields (`[token]`). Pure: unsaved ShopSettings instances."""

from decimal import Decimal

import pytest

from apps.content import live_fields
from apps.shop.models import ShopSettings


def make_shop(**kw) -> ShopSettings:
    base = {
        "shop_name": "NR Gift Shop",
        "legal_name": "NR Srl",
        "vat_number": "01234567890",
        "address_street": "Via Roma 1",
        "address_cap": "50100",
        "address_city": "Firenze",
        "address_province": "FI",
        "email": "info@example.test",
        "phone": "+39 055 123456",
        "opening_hours_it": "Lun 9-18\r\nSab 10-13",
        "opening_hours_en": "Mon 9-18\nSat 10-13",
        "pay_later_limit": Decimal("1500.00"),
        "deposit_min": Decimal("10.00"),
        "deposit_full_below": Decimal("0.00"),
        "free_shipping_threshold": Decimal("60.00"),
        "deposit_pct": 30,
        "ab_expiry_minutes": 30,
        "c_expiry_hours": 48,
        "return_window_days": 14,
    }
    return ShopSettings(**{**base, **kw})


EXPECTED = {
    "shop_name": "NR Gift Shop",
    "legal_name": "NR Srl",
    "vat_number": "01234567890",
    "address": "Via Roma 1, 50100 Firenze (FI)",
    "email": '<a href="mailto:info@example.test">info@example.test</a>',
    "phone": '<a href="tel:+39055123456">+39 055 123456</a>',
    "pay_later_limit": "€1,500.00",
    "deposit_min": "€10.00",
    "deposit_full_below": "€0.00",
    "free_shipping_threshold": "€60.00",
    "deposit_pct": "30%",
    "ab_expiry_minutes": "30",
    "c_expiry_hours": "48",
    "return_window_days": "14",
}
HOURS = {"it": "Lun 9-18<br>Sab 10-13", "en": "Mon 9-18<br>Sat 10-13"}


def test_every_token_has_a_value_and_a_field():
    names = [t.name for t in live_fields.TOKENS]
    assert set(names) == set(EXPECTED) | {"opening_hours"}
    assert set(live_fields.values_for(make_shop(), "it")) == set(names)
    assert {t.kind for t in live_fields.TOKENS} <= {
        "text", "money", "int", "percent", "link", "multiline",
    }  # fmt: skip
    assert all(live_fields.TOKEN_RE.fullmatch(f"[{n}]") for n in names)


@pytest.mark.parametrize("lang", ["it", "en"])
@pytest.mark.parametrize("token", [t.name for t in live_fields.TOKENS])
def test_each_token(token, lang):
    values = live_fields.values_for(make_shop(), lang)
    expected = HOURS[lang] if token == "opening_hours" else EXPECTED[token]
    assert live_fields.render(f"<p>x [{token}]</p>", values) == f"<p>x {expected}</p>"


def test_fallbacks_and_empty_values():
    shop = make_shop(
        legal_name="", opening_hours_en="", email="", phone="", free_shipping_threshold=None,
        address_street="", address_cap="", address_city="", address_province="",
    )  # fmt: skip
    values = live_fields.values_for(shop, "en")
    assert values["legal_name"] == "NR Gift Shop"
    assert values["opening_hours"] == HOURS["it"]
    for name in ("email", "phone", "free_shipping_threshold", "address"):
        assert values[name] == ""
    assert live_fields.render("<p>[free_shipping_threshold].</p>", values) == "<p>.</p>"


def test_values_are_escaped():
    shop = make_shop(legal_name="<b>&", opening_hours_it="<i>\n&", phone='"><b>1')
    values = live_fields.values_for(shop, "it")
    assert values["legal_name"] == "&lt;b&gt;&amp;"
    assert values["opening_hours"] == "&lt;i&gt;<br>&amp;"
    assert "<b>" not in values["phone"]


def test_attributes_are_not_touched():
    html = '<p><a href="https://e.test/[shop_name]">go</a> [shop_name]</p>'
    out = live_fields.render(html, live_fields.values_for(make_shop(), "it"))
    assert out == '<p><a href="https://e.test/[shop_name]">go</a> NR Gift Shop</p>'


def test_inside_a_link_the_value_is_plain():
    values = live_fields.values_for(make_shop(), "it")
    out = live_fields.render(
        '<p><a href="/it/contatti/"><strong>[email]</strong> [phone]</a> [email]</p>', values
    )
    assert out == (
        '<p><a href="/it/contatti/"><strong>info@example.test</strong> +39 055 123456</a> '
        f"{EXPECTED['email']}</p>"
    )


def test_a_value_is_not_expanded_again():
    values = live_fields.values_for(make_shop(legal_name="[vat_number]"), "it")
    assert live_fields.render("<p>[legal_name]</p>", values) == "<p>[vat_number]</p>"


def test_unknown():
    html = '<p><a href="/it/x/[in_href]">[nope]</a> [email] [nope] [other_one] [A] [x]</p>\n'
    assert live_fields.unknown(html) == ["nope", "other_one"]
    values = live_fields.values_for(make_shop(), "it")
    assert "[nope]" in live_fields.render(html, values)
