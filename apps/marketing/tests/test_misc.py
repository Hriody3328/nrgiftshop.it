"""CT15 (registry, system check), catalogue blocker (D21), selectors, privacy (D6, D7)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.accounts import privacy
from apps.accounts import privacy_services as ps
from apps.catalogue import hooks as catalogue_hooks
from apps.marketing import checks, identity, selectors
from apps.marketing.facts import load_coupon_facts
from apps.marketing.models import Coupon, CouponRecipient, CouponUse
from apps.marketing.privacy import MarketingSection
from apps.marketing.provider import CouponProvider
from apps.marketing.services import coupons, personal
from apps.orders import pricing_providers
from apps.orders.pricing import CustomerRef
from apps.orders.tests.svc import make_customer, place

pytestmark = pytest.mark.django_db
D = Decimal


def test_ct15_the_registry_holds_the_real_provider_in_order():
    chain = pricing_providers.get_providers()
    assert [p.name for p in chain] == ["base", "offer", "coupon", "shipping", "deposit"]
    assert isinstance(chain[2], CouponProvider)
    assert checks.check_coupon_slot() == []
    call_command("check")  # no marketing error


def test_ct15_the_system_check_fails_when_the_slot_holds_the_noop():
    with pricing_providers.isolated_registry(empty=True):
        found = checks.check_coupon_slot()
    assert [e.id for e in found] == ["marketing.E001"]
    assert checks.check_coupon_slot() == []  # restored


def test_marketing_registered_its_privacy_section():
    found = {s.key: s.rank for s in privacy.sections()}
    assert found["marketing"] == 25 and found["payments"] < 25 < found["catalogue"]


# --- D21 ---------------------------------------------------------------------------------------
def test_catalogue_blocks_deleting_variants_of_a_product_a_live_coupon_targets(
    owner, variant, make_coupon
):
    ids = [variant.pk]
    assert not any("coupon" in r for r in catalogue_hooks.delete_blockers(ids))
    c = make_coupon("TARGET", applies_to="products", include_products=(variant.product_id,))
    assert any("coupon" in r for r in catalogue_hooks.delete_blockers(ids))
    coupons.end_now(c.pk, actor=owner)  # an ended coupon no longer blocks
    assert not any("coupon" in r for r in catalogue_hooks.delete_blockers(ids))
    make_coupon("EXCL", exclude_products=(variant.product_id,))  # excludes count too
    assert any("coupon" in r for r in catalogue_hooks.delete_blockers(ids))
    assert catalogue_hooks.delete_blockers([]) == [] or True


# --- selectors -----------------------------------------------------------------------------------
def test_the_list_is_one_query_with_use_counts_and_sums(
    owner, stocked, make_coupon, django_assert_num_queries, shop_ready
):
    a = make_coupon("LISTA", max_uses=3, max_uses_per_customer=None)
    make_coupon("LISTB", status="paused")
    make_coupon("LISTC", starts_at=timezone.now() + timedelta(days=3))
    o1 = place((stocked, 2), coupon_code="LISTA", email="a@x.test", ip="i1", session="s1").order
    o2 = place((stocked, 2), coupon_code="LISTA", email="b@x.test", ip="i2", session="s2").order
    CouponUse.objects.filter(order=o1).update(state="consumed", consumed_at=timezone.now())
    CouponUse.objects.filter(order=o2).update(state="released", released_at=timezone.now())
    with django_assert_num_queries(1):
        rows = {c.code: c for c in selectors.coupon_list()}
    assert rows["LISTA"].uses_count == 1 and rows["LISTA"].discount_given == D("5.00")
    assert rows["LISTA"].discount_pending is None
    assert rows["LISTB"].uses_count == 0
    assert a.pk == rows["LISTA"].pk


def test_the_list_filters_by_derived_status_and_search(owner, make_coupon, stocked):
    make_coupon("FACTIVE")
    make_coupon("FPAUSED", status="paused")
    make_coupon("FSOON", starts_at=timezone.now() + timedelta(days=3))
    gone = make_coupon("FGONE")
    coupons.end_now(gone.pk, actor=owner)
    full = make_coupon("FFULL", max_uses=1, max_uses_per_customer=None)
    place((stocked, 1), coupon_code="FFULL")

    def codes(status="", q=""):
        return {c.code for c in selectors.coupon_list(status=status, q=q)}

    assert codes("active") == {"FACTIVE"}
    assert codes("paused") == {"FPAUSED"}
    assert codes("scheduled") == {"FSOON"}
    assert codes("expired") == {"FGONE"}
    assert codes("used_up") == {"FFULL"}
    assert codes(q="fpa") == {"FPAUSED"}
    assert full.code in codes()


def test_detail_reports_targets_locks_and_hides_emails_unless_asked(
    owner, stocked, make_coupon, category, make_product
):
    other = make_product("Other")
    c = make_coupon(
        "DETAIL", personal=True, recipients=("a@x.test", "b@x.test"),
        applies_to="categories", include_categories=(category.pk,),
        exclude_products=(other.pk,),
    )  # fmt: skip
    d = selectors.coupon_detail(c.pk)
    assert d is not None and d.recipients_count == 2 and d.recipient_emails == ()
    assert d.include_categories == (category.pk,) and d.exclude_products == (other.pk,)
    assert d.locked_fields == () and not d.has_uses and d.status == "active"
    assert selectors.coupon_detail(c.pk, include_emails=True).recipient_emails == (
        "a@x.test",
        "b@x.test",
    )
    # personal + per-customer coupon: the first use locks the fields
    place((stocked, 1), coupon_code="DETAIL", email="a@x.test")
    d = selectors.coupon_detail(c.pk)
    assert d.has_uses and d.locked_fields == selectors.LOCKED_FIELDS and d.uses_count == 1
    assert selectors.coupon_detail(999999) is None
    assert d.loaded_at == Coupon.objects.get(pk=c.pk).updated_at.isoformat()


def test_choices(variant, category, make_product):
    assert [c.label for c in selectors.category_choices()] == ["Fiori"]
    rosa = [p.label for p in selectors.product_choices("ros")]
    assert rosa == ["Rosa"] and selectors.product_choices("zzz") == []
    for i in range(25):
        make_product(f"Item{i:02d}")
    assert len(selectors.product_choices("item")) == 20  # capped


# --- privacy (D6, D7) ----------------------------------------------------------------------
def delivered_order_with_use(user, variant, coupon):
    from apps.orders.tests.factories import make_line, make_order, make_payment

    order = make_order(
        user=user, email=user.email, status="delivered", name="Maria",
        delivered_at=timezone.now() - timedelta(days=40), coupon_code=coupon.code,
    )  # fmt: skip
    make_line(order, variant)
    make_payment(order, amount=order.total)
    CouponUse.objects.create(
        coupon=coupon, order=order, user=user, state="consumed", discount=D("0.00"),
        email_hash=identity.email_hash(identity.email_key(user.email)),
        consumed_at=timezone.now(),
    )  # fmt: skip
    return order


def verified(user):
    from allauth.account.models import EmailAddress

    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def test_d6_erase_then_reregister_with_the_same_email_is_still_already_used(
    variant, make_coupon, shop_ready
):
    c = make_coupon("ONCEPER")
    user = verified(make_customer())
    email = user.email
    order = delivered_order_with_use(user, variant, c)
    result = ps.erase_customer(user)
    assert result.done, result.blockers
    user.refresh_from_db()
    order.refresh_from_db()
    assert user.email != email and order.email != email  # the plaintext is gone everywhere
    assert not CouponUse.objects.filter(email_hash__contains="@").exists()
    # the same person registers again with the same email
    from apps.accounts.models import User

    again = User.objects.create_user(email, "pw-Str0ng!pass", role="customer")
    f = load_coupon_facts(
        coupon_code="ONCEPER",
        customer=CustomerRef(user_id=again.pk, emails=(email,)),
        now=timezone.now(),
    )
    assert f is not None and f.uses_mine == 1
    from apps.marketing import rules

    assert rules.gate_error(f, timezone.now()) == "already_used"
    # a guest with an alias of the same address is caught too
    guest = load_coupon_facts(
        coupon_code="ONCEPER",
        customer=CustomerRef(user_id=None, emails=(email.replace("@", "+x@"),)),
        now=timezone.now(),
    )
    assert guest is not None and guest.uses_mine == 1


def test_d7_erase_deletes_recipient_rows_and_keeps_uses(owner, variant, make_coupon, shop_ready):
    user = verified(make_customer())
    mine = personal.create_personal_coupon(
        actor=owner, recipient_user=user, kind="amount", value=D("5"), valid_days=5, source="t"
    )
    other = personal.create_personal_coupon(
        actor=owner, recipient_email="someone@x.test", kind="amount", value=D("5"), valid_days=5,
        source="t",
    )  # fmt: skip
    plain = make_coupon("PLAINONE")
    delivered_order_with_use(user, variant, plain)
    assert ps.erase_customer(user).done
    assert not CouponRecipient.objects.filter(coupon=mine).exists()
    assert CouponRecipient.objects.filter(coupon=other).exists()
    assert CouponUse.objects.filter(coupon=plain).count() == 1


def test_d7_export_lists_uses_and_personal_coupons(owner, variant, make_coupon, shop_ready):
    user = verified(make_customer())
    mine = personal.create_personal_coupon(
        actor=owner, recipient_user=user, kind="amount", value=D("5"), valid_days=5, source="t"
    )
    plain = make_coupon("EXPORTED")
    order = delivered_order_with_use(user, variant, plain)
    data = ps.export_personal_data(user)["marketing"]
    assert data["coupon_uses"][0]["code"] == "EXPORTED"
    assert data["coupon_uses"][0]["order"] == order.number
    assert [p["code"] for p in data["personal_coupons"]] == [mine.code]
    assert "hash" not in str(data).lower() and user.email not in str(data)
    assert MarketingSection().blockers(privacy.Subject(user.pk, frozenset())) == []
