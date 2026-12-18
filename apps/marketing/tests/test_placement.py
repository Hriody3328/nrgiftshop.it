"""The coupon through the real `place_order`: CT04 (service side), CT05, CT06, R1, R7, D6."""

from decimal import Decimal

import pytest

from apps.marketing import identity, rules
from apps.marketing.facts import load_coupon_facts
from apps.marketing.models import Coupon, CouponUse
from apps.marketing.services import coupons
from apps.marketing.tests.test_services_coupons import base
from apps.orders.errors import CouponRefused, PriceChanged
from apps.orders.models import Order, OrderLine
from apps.orders.tests.svc import (
    assert_stock_ok,
    fingerprint_for,
    items_of,
    make_customer,
    place,
)
from apps.stock.models import StockReservation

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def guest_fp(variant, code: str, qty: int = 1) -> str:
    """The fingerprint of a guest's checkout page: R1, the identity is not known there, so the
    per-customer and personal checks are pending and the coupon shows as applied."""
    from apps.orders.fingerprint import make_fingerprint
    from apps.orders.pricing import quote
    from apps.orders.selectors import build_context

    items = items_of((variant, qty))
    ctx = build_context(
        items, delivery_method="standard", cap="50100", payment_option="A", coupon_code=code,
        customer=None,
    )  # fmt: skip
    return make_fingerprint(quote(items, ctx))


def test_place_stores_code_discount_shares_and_a_reserved_use(stocked, make_coupon):
    c = make_coupon("NATALE10")
    o = place((stocked, 2), coupon_code="natale10", email="Buyer@Example.test").order
    assert (o.coupon_code, o.coupon_discount, o.total) == ("NATALE10", D("5.00"), D("50.90"))
    assert sum(OrderLine.objects.filter(order=o).values_list("coupon_share", flat=True)) == D(
        "5.00"
    )
    use = CouponUse.objects.get(order=o)
    assert (use.coupon_id, use.state, use.discount, use.shipping_waived) == (
        c.pk,
        "reserved",
        D("5.00"),
        D("0.00"),
    )
    assert use.email_hash == identity.email_hash("buyer@example.test")
    assert "buyer" not in use.email_hash and use.user_id is None  # D6: no plaintext email


def test_free_shipping_stores_the_code_with_zero_discount_and_the_waived_fee(stocked, make_coupon):
    make_coupon("FREESHIP", kind="free_shipping", value=D("0"))
    o = place((stocked, 2), coupon_code="FREESHIP").order
    assert (o.coupon_code, o.coupon_discount, o.shipping_fee, o.total) == (
        "FREESHIP",
        D("0.00"),
        D("0.00"),
        D("50.00"),
    )
    use = CouponUse.objects.get(order=o)
    assert use.shipping_waived == D("5.90") and use.discount == 0


def test_a_code_that_did_not_apply_stores_nothing(stocked, make_coupon):
    make_coupon("BIGMIN", min_subtotal=D("500"))
    for code in ("BIGMIN", "NOSUCH", "x"):
        o = place((stocked, 1), coupon_code=code, ip=f"ip-{code}", session=f"s-{code}").order
        assert (o.coupon_code, o.coupon_discount) == ("", D("0.00"))
    assert CouponUse.objects.count() == 0


def test_ct06_a_coupon_edited_after_the_page_loaded_is_refused_and_nothing_is_created(
    owner, stocked, make_coupon
):
    c = make_coupon("EDITME")
    fp = fingerprint_for(
        items_of((stocked, 1)), option="A", delivery="standard", cap="50100", user=None,
        coupon_code="EDITME",
    )  # fmt: skip
    coupons.update_coupon(
        c.pk, actor=owner, loaded_at=c.updated_at, data=base(code="editme", name="Edited")
    )
    with pytest.raises(PriceChanged):
        place((stocked, 1), coupon_code="EDITME", fingerprint=fp)
    assert Order.objects.count() == 0 and CouponUse.objects.count() == 0
    assert StockReservation.objects.count() == 0
    assert_stock_ok()


def test_ct06_paused_between_quote_and_submit_gives_a_coupon_refusal(owner, stocked, make_coupon):
    c = make_coupon("PAUSEME")
    fp = fingerprint_for(
        items_of((stocked, 1)), option="A", delivery="standard", cap="50100", user=None,
        coupon_code="PAUSEME",
    )  # fmt: skip
    coupons.pause(c.pk, actor=owner)
    with pytest.raises(CouponRefused) as exc:
        place((stocked, 1), coupon_code="PAUSEME", fingerprint=fp)
    assert exc.value.code == "invalid"
    assert Order.objects.count() == 0 and CouponUse.objects.count() == 0


def test_ended_between_quote_and_submit_gives_expired(owner, stocked, make_coupon):
    c = make_coupon("ENDME")
    fp = fingerprint_for(
        items_of((stocked, 1)), option="A", delivery="standard", cap="50100", user=None,
        coupon_code="ENDME",
    )  # fmt: skip
    coupons.end_now(c.pk, actor=owner)
    with pytest.raises(CouponRefused) as exc:
        place((stocked, 1), coupon_code="ENDME", fingerprint=fp)
    assert exc.value.code == "expired"


def test_total_uses_are_enforced_at_placement(stocked, make_coupon):
    make_coupon("ONCE", max_uses=1, max_uses_per_customer=None)
    fp = guest_fp(stocked, "ONCE")  # the second buyer's page loaded while a use was free
    place((stocked, 1), coupon_code="ONCE", email="a@x.test", ip="i1", session="s1")
    with pytest.raises(CouponRefused) as exc:
        place(
            (stocked, 1), coupon_code="ONCE", email="b@x.test", ip="i2", session="s2",
            fingerprint=fp,
        )  # fmt: skip
    assert exc.value.code == "used_up"
    assert Order.objects.count() == 1


def test_ct04_a_guest_quote_is_pending_and_placement_decides(stocked, make_coupon):
    """R1: no email oracle before placement; the same email twice is refused at placement only."""
    from apps.orders.pricing import quote
    from apps.orders.selectors import build_context

    make_coupon("ONEEACH")  # per customer 1
    place((stocked, 1), coupon_code="ONEEACH", email="a@x.test", ip="i1", session="s1")
    items = items_of((stocked, 1))
    ctx = build_context(
        items, delivery_method="standard", cap="50100", payment_option="A", coupon_code="ONEEACH",
        customer=None,
    )  # fmt: skip
    q = quote(items, ctx)
    assert q.coupon_code == "ONEEACH" and "pending" in q.notes  # the drawer cannot tell
    with pytest.raises(CouponRefused) as exc:
        place(
            (stocked, 1), coupon_code="ONEEACH", email="a@x.test", ip="i2", session="s2",
            fingerprint=guest_fp(stocked, "ONEEACH"),
        )  # fmt: skip
    assert exc.value.code == "already_used"


def test_r7_plus_tags_and_the_account_email_count_as_the_same_customer(stocked, make_coupon):
    make_coupon("ALIAS")
    place((stocked, 1), coupon_code="ALIAS", email="anna+one@x.test", ip="i1", session="s1")
    fp = guest_fp(stocked, "ALIAS")
    with pytest.raises(CouponRefused) as exc:
        place(
            (stocked, 1), coupon_code="ALIAS", email="ANNA+two@x.test", ip="i2", session="s2",
            fingerprint=fp,
        )  # fmt: skip
    assert exc.value.code == "already_used"
    # a logged-in buyer whose account email matches an earlier guest use is the same customer
    user = make_customer()
    place((stocked, 1), coupon_code="ALIAS", email=user.email, ip="i3", session="s3")
    with pytest.raises(CouponRefused):
        place(
            (stocked, 1),
            coupon_code="ALIAS",
            user=user,
            email="other@x.test",
            ip="i4",
            session="s4",
            fingerprint=fp,
        )
    other = make_customer()
    place(
        (stocked, 1), coupon_code="ALIAS", user=other, email="fresh@x.test", ip="i5", session="s5"
    )
    # the use belongs to the user AND carries the hash of the order email
    assert CouponUse.objects.filter(user=other).count() == 1


def test_personal_coupon_works_for_the_recipient_only(owner, stocked, make_coupon):
    make_coupon("FORANNA", personal=True, recipients=("anna@x.test",))
    with pytest.raises(CouponRefused) as exc:
        place(
            (stocked, 1), coupon_code="FORANNA", email="bob@x.test", ip="i1", session="s1",
            fingerprint=guest_fp(stocked, "FORANNA"),
        )  # fmt: skip
    assert exc.value.code == "invalid"
    o = place(
        (stocked, 1), coupon_code="FORANNA", email="Anna+x@X.test", ip="i2", session="s2"
    ).order
    assert o.coupon_code == "FORANNA"


def test_personal_coupon_matches_the_account_by_user_id(stocked, make_coupon, make_user):
    user = make_customer()
    make_coupon("FORUSER", personal=True, recipients=(user.email,))
    o = place((stocked, 1), coupon_code="FORUSER", user=user, email="whatever@x.test").order
    assert o.coupon_code == "FORUSER"


def test_facts_for_a_k1_invalid_code_cost_no_query(django_assert_num_queries):
    with django_assert_num_queries(0):
        assert load_coupon_facts(coupon_code="x", customer=None, now=None) is None  # type: ignore[arg-type]
        assert load_coupon_facts(coupon_code="bad code", customer=None, now=None) is None  # type: ignore[arg-type]


def test_ct14_facts_load_in_at_most_four_queries(
    owner, django_assert_max_num_queries, make_coupon, category
):
    from django.utils import timezone

    from apps.orders.pricing import CustomerRef

    user = make_customer()
    make_coupon(
        "BUSY", personal=True, recipients=(user.email,), max_uses=10,
        applies_to="categories", include_categories=(category.pk,),
    )  # fmt: skip
    ref = CustomerRef(user_id=user.pk, emails=(user.email,))
    with django_assert_max_num_queries(4):
        f = load_coupon_facts(coupon_code="busy", customer=ref, now=timezone.now())
    assert f is not None and f.recipient_match and f.include_categories == {category.pk}


def test_unknown_code_is_one_query(django_assert_num_queries):
    from django.utils import timezone

    with django_assert_num_queries(1):
        assert load_coupon_facts(coupon_code="NOSUCH", customer=None, now=timezone.now()) is None


def test_the_error_keys_of_reserve_are_rules_keys():
    assert {rules.INVALID, rules.EXPIRED, rules.USED_UP, rules.ALREADY_USED} == {
        "invalid", "expired", "used_up", "already_used"
    }  # fmt: skip


def test_coupon_count_is_unchanged_by_placing(stocked, make_coupon):
    make_coupon("KEEP")
    before = Coupon.objects.count()
    place((stocked, 1), coupon_code="KEEP")
    assert Coupon.objects.count() == before
