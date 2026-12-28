"""plan-011 fix round 1: free-shipping scope (2), catalogue blocker (7), preview sample ids (8),
link middleware (10, 14), K20 counter identity (3, unit side), stale-coupon error shape (1)."""

from decimal import Decimal

import pytest

from apps.catalogue.models import Variant
from apps.catalogue.services import options
from apps.catalogue.services.prices import FROM_PRODUCT
from apps.catalogue.services.variants import add_variant
from apps.core.models import RateBucket
from apps.marketing import catalogue_hooks
from apps.marketing.models import CouponTarget
from apps.marketing.presenter import build_line
from apps.marketing.preview import preview
from apps.marketing.services.coupons import CouponInput
from apps.orders.errors import PriceChanged
from apps.orders.services.counter import counter_quote
from apps.orders.tests.svc import items_of

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def limiter(monkeypatch):
    """pytest-django wraps each test in a transaction, which the limiter refuses."""
    from apps.core import ratelimit
    from apps.marketing.tests.test_middleware import _NotAtomic

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    RateBucket.objects.all().delete()


# --- 2: free shipping stores no scope ------------------------------------------------------------
def test_free_shipping_forces_whole_cart_and_no_targets(make_coupon, variant, category):
    c = make_coupon(
        "FREESHIP",
        kind="free_shipping",
        applies_to="products",
        include_products=(variant.product_id,),
        exclude_categories=(category.pk,),
    )
    assert c.applies_to == "all"
    assert not CouponTarget.objects.filter(coupon=c).exists()


# --- 7: the catalogue blocker only fires when every variant would go ----------------------------
def test_blocker_allows_deleting_one_of_several_variants(owner, variant, make_coupon):
    product = variant.product
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    second = add_variant(
        product,
        actor=owner,
        source=FROM_PRODUCT,
        value1=option.values.get(value_it="M"),
        price="12",
    )
    make_coupon("TARGET7", applies_to="products", include_products=(product.pk,))
    assert catalogue_hooks.variants_on_live_coupons([second.pk]) == []
    both = list(Variant.objects.filter(product=product).values_list("pk", flat=True))
    assert catalogue_hooks.variants_on_live_coupons(both)  # all of them: blocked


# --- 8: the preview sample is not a real catalogue row --------------------------------------------
def test_preview_sample_ids_are_zero(variant, category, shop_ready):
    from apps.marketing import preview as pv

    assert pv.SAMPLE_REF == 0
    result = preview(
        CouponInput(
            code="PV8B",
            name="x",
            kind="percent",
            value=D("10"),
            exclude_products=(variant.product_id,),
            exclude_categories=(category.pk,),
        )
    )
    assert result.errors == {}
    assert result.quote is not None and result.quote.coupon_discount == D("6.00")


# --- 10 / 14: link middleware --------------------------------------------------------------------
def test_location_keeps_an_encoded_question_mark(client, limiter):
    r = client.get("/it/a%3Fb/?coupon=natale10&y=1")
    assert r.status_code == 302 and r["Location"] == "/it/a%3Fb/?y=1"
    r = client.get("/it/a%23b/?coupon=natale10")
    assert r["Location"] == "/it/a%23b/"


def test_a_subresource_request_is_passed_through_untouched(client, limiter):
    for headers in (
        {"HTTP_SEC_FETCH_MODE": "no-cors", "HTTP_SEC_FETCH_DEST": "image"},
        {"HTTP_SEC_FETCH_DEST": "image"},
        {"HTTP_SEC_FETCH_MODE": "cors"},
    ):
        r = client.get("/it/?coupon=natale10", **headers)
        assert r.status_code != 302 or "coupon" not in r.get("Location", "coupon")
        assert client.session.get("coupon_code", "") == ""
    assert not RateBucket.objects.exists()  # nothing was counted


def test_many_images_do_not_burn_the_bucket_but_a_navigation_still_works(client, limiter):
    for _ in range(25):
        client.get("/it/?coupon=aaa", HTTP_SEC_FETCH_MODE="no-cors", HTTP_SEC_FETCH_DEST="image")
    r = client.get(
        "/it/?coupon=natale10", HTTP_SEC_FETCH_MODE="navigate", HTTP_SEC_FETCH_DEST="document"
    )
    assert r.status_code == 302 and client.session.get("coupon_code") == "NATALE10"
    plain = client.get("/it/?coupon=second2")  # no Sec-Fetch headers: as before
    assert plain.status_code == 302 and client.session.get("coupon_code") == "SECOND2"


# --- 3: K20, an empty ref means nobody -----------------------------------------------------------
def test_counter_quote_without_customer_refuses_a_personal_code(stocked, make_coupon):
    make_coupon("PERS3", personal=True, recipients=("a@x.test",), max_uses_per_customer=None)
    q = counter_quote(items_of((stocked, 1)), coupon_code="PERS3")
    assert not q.coupon_code and q.coupon_error == "invalid"


def test_counter_quote_without_customer_has_no_pending_note(stocked, make_coupon):
    make_coupon("PERC3")  # one per customer: skipped without a customer, no "pending"
    q = counter_quote(items_of((stocked, 1)), coupon_code="PERC3")
    assert q.coupon_code == "PERC3" and q.coupon_discount > 0
    assert build_line(q, lang="en", typed_code="PERC3").notes == ()  # not "checked at checkout"


# --- 1: the error shape ---------------------------------------------------------------------


def test_price_changed_without_a_quote_has_an_empty_extra():
    assert PriceChanged("x").extra.get("quote") is None
