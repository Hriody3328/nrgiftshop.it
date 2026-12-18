"""The coupon line presenter and the shared partial (R11, K22, K24, K29, D16), plus the preview."""

import re
from decimal import Decimal

import pytest
from django.template.loader import render_to_string
from django.utils import translation

from apps.marketing import messages, presenter
from apps.marketing.preview import preview
from apps.marketing.services.coupons import CouponInput
from apps.marketing.tests.helpers import facts, price
from apps.orders.tests.pricing_helpers import item

D = Decimal


def render(line) -> str:
    return render_to_string("marketing/_coupon_line.html", {"line": line})


def test_nothing_typed_gives_no_line_and_an_empty_partial():
    q = price(None, item(1, 1), code="")
    assert presenter.build_line(q, lang="it") is None
    assert render(None).strip() == ""


def test_applied_percent_line_uses_the_owner_text_per_language_and_format_eur():
    q = price(
        facts(value=D("20"), text_it="Sconto di Natale", text_en="Christmas deal"), item(1, 3)
    )
    it = presenter.build_line(
        q, lang="it", text_it="Sconto di Natale", text_en="Christmas deal", kind="percent",
        value=D("20"),
    )  # fmt: skip
    en = presenter.build_line(
        q, lang="en", text_it="Sconto di Natale", text_en="Christmas deal", kind="percent",
        value=D("20"),
    )  # fmt: skip
    assert it.applied and it.code == "NATALE10" and it.amount_text == "-€6.00"
    assert it.label == "Sconto di Natale" and en.label == "Christmas deal"
    html = render(en)
    assert "NATALE10" in html and "-€6.00" in html and "Christmas deal" in html
    assert 'role="alert"' not in html


def test_without_an_owner_text_a_generic_description_is_used():
    q = price(facts(value=D("20")), item(1, 3))
    line = presenter.build_line(q, lang="en", kind="percent", value=D("20"))
    assert line.label == "20% off"
    amount = presenter.build_line(q, lang="en", kind="amount", value=D("5"))
    assert amount.label == "€5.00 off"
    free = presenter.build_line(q, lang="en", kind="free_shipping")
    assert free.label == "Free shipping"


def test_free_shipping_line_says_free_shipping_not_a_zero_amount():
    q = price(facts(kind="free_shipping", value=D("0")), item(1, 1))
    line = presenter.build_line(q, lang="en", kind="free_shipping")
    assert line.free_shipping and line.amount_text == "Free shipping" and line.discount == 0


@pytest.mark.parametrize(
    "over,key,hard",
    [
        ({"status": "paused"}, "invalid", True),
        ({"max_uses": 1, "uses_total": 1}, "used_up", True),
        ({"min_subtotal": D("40.00")}, "minimum", False),
    ],
)
def test_error_line_has_the_message_and_hardness(over, key, hard):
    q = price(facts(**over), item(1, 3))  # 30.00
    line = presenter.build_line(q, lang="en", typed_code="NATALE10")
    assert not line.applied and line.error_key == key and line.hard is hard
    assert line.code == "NATALE10" and line.message
    html = render(line)
    assert ('role="alert"' in html) is hard


def test_minimum_message_carries_the_missing_amount_in_both_languages():
    q = price(facts(min_subtotal=D("40.00")), item(1, 3))
    assert "€10.00" in presenter.build_line(q, lang="en").message
    it = presenter.build_line(q, lang="it").message
    assert "€10.00" in it  # D16: English digits and euro sign in every language


def test_pending_and_shipping_notes_are_listed():
    q = price(facts(identity_known=False, personal=True), item(1, 3))
    line = presenter.build_line(q, lang="en")
    with translation.override("en"):  # the expected text in the line's language
        assert str(messages.TEXTS["pending"]) in line.notes
    q = price(facts(), item(1, 6))  # R4
    assert "With this code shipping is no longer free." in presenter.build_line(q, lang="en").notes


def test_the_partial_has_no_inline_script_style_or_hx_on():
    q = price(facts(), item(1, 3))
    html = render(presenter.build_line(q, lang="en", text_en="x"))
    assert not re.search(r"<script|style=|hx-on", html)


@pytest.mark.django_db
def test_coupon_line_reads_the_text_of_the_applied_coupon(make_coupon, stocked):
    from apps.orders.pricing import quote
    from apps.orders.selectors import build_context
    from apps.orders.tests.svc import items_of

    make_coupon("TEXTED", text_it="Ciao sconto", text_en="Hello deal")
    items = items_of((stocked, 2))
    ctx = build_context(
        items, delivery_method="standard", cap="50100", payment_option="A", coupon_code="texted",
    )  # fmt: skip
    line = presenter.coupon_line(quote(items, ctx), lang="it")
    assert line.applied and line.label == "Ciao sconto" and line.amount_text == "-€5.00"
    with translation.override("it"):
        none = presenter.coupon_line(
            quote(
                items,
                build_context(items, delivery_method="standard", cap="50100", payment_option="A"),
            ),
            lang="it",
        )
    assert none is None


@pytest.mark.django_db
def test_preview_renders_both_languages_and_writes_nothing(
    shop_ready, category, django_assert_num_queries
):
    from apps.marketing.models import Coupon

    data = CouponInput(
        code="prev1", name="Preview", kind="percent", value=D("10"), text_it="Dieci", text_en="Ten"
    )
    result = preview(data, sample_subtotal=D("60.00"))
    assert result.errors == {} and result.quote.coupon_discount == D("6.00")
    assert result.it.label == "Dieci" and result.en.label == "Ten"
    assert Coupon.objects.count() == 0
    bad = preview(CouponInput(code="x", name="", kind="percent", value=D("0")))
    assert bad.it is None and {"code", "name", "value"} <= set(bad.errors)
    scoped = preview(
        CouponInput(
            code="prev2",
            name="Scoped",
            kind="percent",
            value=D("10"),
            applies_to="products",
            include_products=(),
        )
    )
    assert "include_products" in scoped.errors
