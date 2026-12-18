"""create / update / pause / resume / end_now (K25-K27), validation and audit."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.actors import SYSTEM
from apps.audit.models import ActivityLog
from apps.marketing import errors
from apps.marketing.models import Coupon, CouponRecipient, CouponTarget, CouponUse
from apps.marketing.services import coupons
from apps.marketing.services.coupons import CouponInput

pytestmark = pytest.mark.django_db
D = Decimal


def base(**kw) -> CouponInput:
    values = {"code": "natale10", "name": "Christmas", "kind": "percent", "value": D("10")}
    values.update(kw)
    return CouponInput(**values)


def test_create_stores_the_normalised_code_and_audits_without_emails(owner, make_user):
    anna = make_user("anna@example.test", "customer")
    c = coupons.create_coupon(
        actor=owner,
        data=base(personal=True, recipients=("Anna+x@Example.test", "new@example.test")),
    )
    assert c.code == "NATALE10" and c.created_by_id == owner.pk and c.updated_at is not None
    rows = {r.email_key: r.user_id for r in CouponRecipient.objects.filter(coupon=c)}
    assert rows == {"anna@example.test": anna.pk, "new@example.test": None}  # Q5: matched at save
    log = ActivityLog.objects.get(action="marketing.coupon.created")
    assert log.data == {"coupon_id": c.pk, "code": "NATALE10", "recipients": 2}
    assert "example.test" not in str(log.data)


def test_create_is_owner_only_and_rechecks_a_fresh_actor(owner, staff):
    with pytest.raises(errors.PermissionDeniedError):
        coupons.create_coupon(actor=staff, data=base())
    type(owner).objects.filter(pk=owner.pk).update(is_active=False)  # deactivated while waiting
    assert owner.is_active  # the object in hand still says active
    with pytest.raises(errors.PermissionDeniedError):
        coupons.create_coupon(actor=owner, data=base())
    assert Coupon.objects.count() == 0


def test_system_may_create(db):
    assert coupons.create_coupon(actor=SYSTEM, data=base()).created_by_id is None


@pytest.mark.parametrize(
    "over,field",
    [
        ({"code": "a"}, "code"),
        ({"code": "-bad"}, "code"),
        ({"name": ""}, "name"),
        ({"kind": "nope"}, "kind"),
        ({"value": D("0")}, "value"),
        ({"value": D("101")}, "value"),
        ({"kind": "amount", "value": D("0")}, "value"),
        ({"max_discount": D("0")}, "max_discount"),
        ({"ends_at": timezone.now() - timedelta(days=1), "starts_at": timezone.now()}, "ends_at"),
        ({"min_subtotal": D("-1")}, "min_subtotal"),
        ({"max_uses": 0}, "max_uses"),
        ({"max_uses_per_customer": 0}, "max_uses_per_customer"),
        ({"applies_to": "categories"}, "include_categories"),  # R15
        ({"applies_to": "products"}, "include_products"),
        ({"personal": True}, "recipients"),
        ({"personal": True, "recipients": ("not-an-email",)}, "recipients"),
        ({"include_products": (999999,), "applies_to": "products"}, "include_products"),
    ],
)
def test_validation_is_422_and_writes_nothing(owner, over, field):
    with pytest.raises(errors.ValidationFailed) as exc:
        coupons.create_coupon(actor=owner, data=base(**over))
    assert field in exc.value.errors and exc.value.status == 422
    assert Coupon.objects.count() == 0


def test_more_than_50_recipients_is_refused(owner):
    many = tuple(f"u{i}@example.test" for i in range(51))
    with pytest.raises(errors.ValidationFailed) as exc:
        coupons.create_coupon(actor=owner, data=base(personal=True, recipients=many))
    assert "recipients" in exc.value.errors


def test_duplicate_code_is_a_validation_error(owner, make_coupon):
    make_coupon("DUP")
    with pytest.raises(errors.ValidationFailed) as exc:
        coupons.create_coupon(actor=owner, data=base(code="dup"))
    assert "code" in exc.value.errors


def test_free_shipping_forces_value_zero_and_no_cap(owner):
    c = coupons.create_coupon(actor=owner, data=base(kind="free_shipping", max_discount=D("5")))
    assert (c.value, c.max_discount) == (D("0.00"), None)


def test_targets_are_written(owner, category, variant):
    c = coupons.create_coupon(
        actor=owner,
        data=base(
            applies_to="products",
            include_products=(variant.product_id,),
            exclude_categories=(category.pk,),
        ),
    )
    assert set(
        CouponTarget.objects.filter(coupon=c).values_list("mode", "product_id", "category_id")
    ) == {
        ("include", variant.product_id, None),
        ("exclude", None, category.pk),
    }


def test_update_changes_fields_bumps_the_stamp_and_audits_field_names(owner, make_coupon):
    c = make_coupon("UPD")
    old = c.updated_at
    new = coupons.update_coupon(
        c.pk, actor=owner, loaded_at=old, data=base(code="upd", name="Renamed", value=D("20"))
    )
    assert new.name == "Renamed" and new.value == D("20.00") and new.updated_at > old
    log = ActivityLog.objects.get(action="marketing.coupon.updated")
    assert set(log.data["fields"]) == {"name", "value"} and log.data["code"] == "UPD"


def test_stale_loaded_at_is_a_409_and_writes_nothing(owner, make_coupon):
    c = make_coupon("STALE")
    old = c.updated_at
    coupons.update_coupon(c.pk, actor=owner, loaded_at=old, data=base(code="stale", name="A"))
    with pytest.raises(errors.StaleCoupon) as exc:
        coupons.update_coupon(c.pk, actor=owner, loaded_at=old, data=base(code="stale", name="B"))
    assert exc.value.status == 409
    assert Coupon.objects.get(pk=c.pk).name == "A"


def test_update_is_owner_only(owner, staff, make_coupon):
    c = make_coupon("OWN")
    with pytest.raises(errors.PermissionDeniedError):
        coupons.update_coupon(c.pk, actor=staff, loaded_at=c.updated_at, data=base(code="own"))


def test_unknown_coupon_is_not_found(owner):
    with pytest.raises(errors.CouponNotFound):
        coupons.pause(123456, actor=owner)


def _use(coupon, order, state="reserved"):
    return CouponUse.objects.create(
        coupon=coupon,
        order=order,
        state=state,
        discount=D("1.00"),
        released_at=timezone.now() if state == "released" else None,
        consumed_at=timezone.now() if state == "consumed" else None,
    )


@pytest.fixture
def an_order(stocked):
    from apps.orders.tests.svc import place

    return place((stocked, 1)).order


def test_k26_locked_fields_after_the_first_use(owner, make_coupon, an_order):
    c = make_coupon("LOCK")
    _use(c, an_order, "released")  # any use row locks, even a released one
    for over in (
        {"code": "other"},
        {"kind": "amount"},
        {"value": D("11")},
        {"max_discount": D("5")},
    ):
        data = replace(base(code="lock"), **over)
        with pytest.raises(errors.LockedField) as exc:
            coupons.update_coupon(c.pk, actor=owner, loaded_at=c.updated_at, data=data)
        assert exc.value.status == 409 and exc.value.fields
    ok = coupons.update_coupon(
        c.pk, actor=owner, loaded_at=c.updated_at, data=base(code="lock", name="Still ok")
    )
    assert ok.name == "Still ok"


def test_k26_max_uses_cannot_go_below_the_used_count(owner, make_coupon, stocked):
    from apps.orders.tests.svc import place

    c = make_coupon("CAP", max_uses=5, max_uses_per_customer=None)
    for i in range(2):
        order = place((stocked, 1), ip=f"ip-{i}", session=f"s-{i}").order
        _use(c, order, "reserved")
    with pytest.raises(errors.ValidationFailed) as exc:
        coupons.update_coupon(
            c.pk,
            actor=owner,
            loaded_at=c.updated_at,
            data=base(code="cap", max_uses=1, max_uses_per_customer=None),
        )
    assert "max_uses" in exc.value.errors
    two = coupons.update_coupon(
        c.pk,
        actor=owner,
        loaded_at=c.updated_at,
        data=base(code="cap", max_uses=2, max_uses_per_customer=None),
    )
    assert two.max_uses == 2


def test_pause_resume_are_idempotent_audited_and_bump_the_stamp(owner, make_coupon):
    c = make_coupon("PAUSE1")
    p = coupons.pause(c.pk, actor=owner)
    assert p.status == "paused" and p.updated_at > c.updated_at
    again = coupons.pause(c.pk, actor=owner)
    assert again.updated_at == p.updated_at
    r = coupons.resume(c.pk, actor=owner)
    assert r.status == "active"
    assert list(
        ActivityLog.objects.filter(action__startswith="marketing.coupon.")
        .order_by("id")
        .values_list("action", flat=True)
    ) == ["marketing.coupon.created", "marketing.coupon.paused", "marketing.coupon.resumed"]


def test_end_now_sets_the_end_refuses_before_start_and_is_a_noop_when_ended(owner, make_coupon):
    c = make_coupon("END")
    e = coupons.end_now(c.pk, actor=owner)
    assert e.ends_at is not None and e.ends_at <= timezone.now()
    assert coupons.end_now(c.pk, actor=owner).ends_at == e.ends_at
    future = make_coupon("SOON", starts_at=timezone.now() + timedelta(days=2))
    with pytest.raises(errors.CouponStateError) as exc:
        coupons.end_now(future.pk, actor=owner)
    assert exc.value.status == 409


def test_generate_code_is_valid_unique_and_prefixable(db):
    from apps.marketing.identity import normalize_code

    code = coupons.generate_code()
    assert len(code) == 8 and normalize_code(code) == code
    assert coupons.generate_code(prefix="X-").startswith("X-")
