"""T6 owner only, T7 stale, T7b parallel saves, T8 audit, T9 payment rules, T11 CAP lists,
T12 logo."""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.utils import timezone

from apps.accounts.actors import SYSTEM
from apps.accounts.models import User
from apps.audit.models import ActivityLog
from apps.shop import hooks, selectors
from apps.shop.errors import (
    ImageRejectedError,
    PermissionDeniedError,
    StaleEditError,
    ValidationFailed,
)
from apps.shop.models import CapZone, ShopSettings
from apps.shop.services import settings as svc
from apps.shop.services.shipping import update_shipping

pytestmark = pytest.mark.django_db

INFO = {
    "shop_name": "NR Gift Shop",
    "legal_name": "NR Srl",
    "vat_number": "IT 123 456 789 03",
    "address_street": "Via Roma 1",
    "address_cap": "50100",
    "address_city": "Firenze",
    "address_province": "fi",
    "phone": "055 123456",
    "email": "Info@Example.test",
    "opening_hours_it": "Lun-Sab 9-19",
    "opening_hours_en": "Mon-Sat 9-19",
}


def _log(section: str | None = None):
    qs = ActivityLog.objects.filter(action="shop.settings_changed")
    return qs.filter(data__section=section) if section else qs


def _info(owner, shop, **kw):
    return svc.update_shop_info(actor=owner, loaded_at=shop.shop_info_updated_at, **{**INFO, **kw})


def _pay(owner, shop, data):
    return svc.update_payments(actor=owner, loaded_at=shop.payments_updated_at, data=data)


# --- T6 ---------------------------------------------------------------------
@pytest.mark.parametrize("who", [None, "staff", "customer", "inactive_owner"])
def test_t6_owner_only(shop, owner, staff, customer, payments_input, who):
    actor = {
        None: None,
        "staff": staff,
        "customer": customer,
        "inactive_owner": owner,
    }[who]
    if who == "inactive_owner":
        User.objects.filter(pk=owner.pk).update(is_active=False)
        actor.refresh_from_db()
    t = timezone.now()
    with pytest.raises(PermissionDeniedError):
        svc.update_shop_info(actor=actor, loaded_at=t, **INFO)
    with pytest.raises(PermissionDeniedError):
        svc.update_payments(actor=actor, loaded_at=t, data=payments_input())
    with pytest.raises(PermissionDeniedError):
        update_shipping(
            actor=actor, loaded_at=t, free_shipping_threshold=None, methods={}, express_caps=""
        )
    assert not _log().exists()


def test_t6_actor_demoted_after_the_request_began(shop, owner, payments_input):
    stale_actor = User.objects.get(pk=owner.pk)  # python object still says "owner"
    User.objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
    with pytest.raises(PermissionDeniedError):
        _pay(stale_actor, shop, payments_input(deposit_pct=35))
    assert ShopSettings.objects.get(pk=1).deposit_pct == 30


def test_t6_system_may_save(shop, payments_input):
    _pay(SYSTEM, shop, payments_input(deposit_pct=40))
    assert ShopSettings.objects.get(pk=1).deposit_pct == 40
    assert _log("payments").get().actor is None


# --- T7 ---------------------------------------------------------------------
def test_t7_stale_edit_and_independent_stamps(shop, owner, payments_input):
    loaded_pay, loaded_ship = shop.payments_updated_at, shop.shipping_updated_at
    update_shipping(
        actor=owner,
        loaded_at=loaded_ship,
        free_shipping_threshold=Decimal("70"),
        methods={},
        express_caps="",
    )
    # Saving Shipping did not make the open Payments form stale.
    svc.update_payments(actor=owner, loaded_at=loaded_pay, data=payments_input(deposit_pct=35))
    # The same Payments form again is stale now.
    with pytest.raises(StaleEditError):
        svc.update_payments(actor=owner, loaded_at=loaded_pay, data=payments_input(deposit_pct=40))
    with pytest.raises(StaleEditError):
        svc.update_shop_info(
            actor=owner, loaded_at=shop.shop_info_updated_at - timedelta(seconds=1), **INFO
        )
    assert ShopSettings.objects.get(pk=1).deposit_pct == 35


@pytest.mark.django_db(transaction=True)
def test_t7b_parallel_shipping_and_payments_saves_keep_both(shop, owner, payments_input):
    ship_at, pay_at = shop.shipping_updated_at, shop.payments_updated_at
    results: list[str] = []
    barrier = threading.Barrier(2)

    def ship() -> None:
        try:
            barrier.wait()
            update_shipping(
                actor=owner,
                loaded_at=ship_at,
                free_shipping_threshold=Decimal("80"),
                methods={},
                express_caps="50100",
            )
            results.append("ship")
        finally:
            connection.close()

    def pay() -> None:
        try:
            barrier.wait()
            svc.update_payments(
                actor=owner, loaded_at=pay_at, data=payments_input(deposit_pct=45, cod_caps="50100")
            )
            results.append("pay")
        finally:
            connection.close()

    threads = [threading.Thread(target=ship), threading.Thread(target=pay)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["pay", "ship"]
    row = ShopSettings.objects.get(pk=1)
    assert (row.free_shipping_threshold, row.deposit_pct) == (Decimal("80.00"), 45)
    assert selectors.cap_list("express") == ["50100"] and selectors.cap_list("cod") == ["50100"]
    assert _log().count() == 2


@pytest.mark.django_db(transaction=True)
def test_t7c_parallel_payments_saves_with_the_same_stamp_one_wins(shop, owner, payments_input):
    pay_at = shop.payments_updated_at
    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def pay(pct: int) -> None:
        try:
            barrier.wait()
            svc.update_payments(actor=owner, loaded_at=pay_at, data=payments_input(deposit_pct=pct))
            outcomes.append("saved")
        except StaleEditError:
            outcomes.append("stale")
        finally:
            connection.close()

    threads = [threading.Thread(target=pay, args=(pct,)) for pct in (41, 42)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["saved", "stale"]
    assert ShopSettings.objects.get(pk=1).deposit_pct in (41, 42)
    assert _log("payments").count() == 1


# --- T8 ---------------------------------------------------------------------
def test_t8_audit_exact_old_new_and_noop_writes_nothing(shop, owner, payments_input):
    row = _pay(owner, shop, payments_input(deposit_pct=35, deposit_min=Decimal("12.5")))
    entry = _log("payments").get()
    assert entry.actor_id == owner.pk
    assert entry.object_type == "shop.settings" and entry.object_id == "1"
    assert entry.data["changes"] == {
        "deposit_pct": [30, 35],
        "deposit_min": ["10.00", "12.50"],
    }
    stamp = row.payments_updated_at
    again = _pay(owner, row, payments_input(deposit_pct=35, deposit_min=Decimal("12.5")))
    assert _log("payments").count() == 1  # nothing changed: no row
    assert ShopSettings.objects.get(pk=1).payments_updated_at == stamp == again.payments_updated_at


def test_t8_shop_info_normalisation_and_log(shop, owner):
    row = _info(owner, shop)
    assert (row.vat_number, row.address_province, row.email, row.phone) == (
        "12345678903",
        "FI",
        "info@example.test",
        "055123456",
    )
    entry = _log("shop").get()
    assert entry.data["changes"]["vat_number"] == ["", "12345678903"]
    assert "logo" not in entry.data["changes"]


def test_social_fields_save_normalise_and_log_one_row(shop, owner):
    row = _info(
        owner,
        shop,
        whatsapp="+39 333-123 4567",
        instagram_url="https://www.instagram.com/nrgift",
        facebook_url="https://facebook.com/nrgift",
    )
    assert row.whatsapp == "+393331234567"
    assert row.instagram_url == "https://www.instagram.com/nrgift"
    assert row.facebook_url == "https://facebook.com/nrgift"
    entry = _log("shop").get()
    assert entry.data["changes"]["whatsapp"] == ["", "+393331234567"]
    assert entry.data["changes"]["facebook_url"] == ["", "https://facebook.com/nrgift"]
    stamp = row.shop_info_updated_at
    again = _info(
        owner,
        row,
        whatsapp="+393331234567",
        instagram_url="https://www.instagram.com/nrgift",
        facebook_url="https://facebook.com/nrgift",
    )
    assert _log("shop").count() == 1 and again.shop_info_updated_at == stamp


def test_old_callers_without_social_args_keep_working(shop, owner):
    row = _info(owner, shop)
    assert (row.whatsapp, row.instagram_url, row.facebook_url) == ("", "", "")


def test_t8_update_fields_are_per_section(shop, owner, payments_input):
    """A payments save never rewrites shop-info columns (a stale object cannot clobber them)."""
    ShopSettings.objects.filter(pk=1).update(shop_name="Changed elsewhere")
    _pay(owner, shop, payments_input(deposit_pct=33))
    assert ShopSettings.objects.get(pk=1).shop_name == "Changed elsewhere"


def test_t8_hook_fires_once_per_changed_save(shop, owner, payments_input):
    calls: list[tuple] = []
    hooks.register_settings_changed(lambda s, a, c: calls.append((s, a, c)))
    _pay(owner, shop, payments_input(deposit_pct=36))
    assert len(calls) == 1 and calls[0][0] == "payments" and calls[0][1] == owner.pk
    row = ShopSettings.objects.get(pk=1)
    _pay(owner, row, payments_input(deposit_pct=36))
    assert len(calls) == 1


def test_t8_hook_failure_rolls_the_save_back(shop, owner, payments_input):
    def boom(*_a):
        raise RuntimeError("alert failed")

    hooks.register_settings_changed(boom)
    with pytest.raises(RuntimeError):
        _pay(owner, shop, payments_input(deposit_pct=36))
    assert ShopSettings.objects.get(pk=1).deposit_pct == 30
    assert not _log().exists()


# --- T9 ---------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kw", "field"),
    [
        ({"deposit_pct": 101}, "deposit_pct"),
        ({"deposit_pct": -1}, "deposit_pct"),
        ({"deposit_pct": True}, "deposit_pct"),
        ({"deposit_min": Decimal("-1")}, "deposit_min"),
        ({"deposit_min": Decimal("0.99")}, "deposit_min"),  # A4: B on needs >= 1.00
        ({"deposit_min": Decimal("NaN")}, "deposit_min"),
        ({"deposit_min": Decimal("Infinity")}, "deposit_min"),
        ({"deposit_min": Decimal(10**8)}, "deposit_min"),
        ({"deposit_min": 1.5}, "deposit_min"),
        ({"deposit_full_below": Decimal("-1")}, "deposit_full_below"),
        ({"pay_later_limit": Decimal("0")}, "pay_later_limit"),
        ({"pay_later_limit": Decimal("1e30")}, "pay_later_limit"),
        ({"option_a_enabled": False}, "option_a_enabled"),
        ({"cod_caps": "1234"}, "cod_caps"),
    ],
)
def test_t9_payment_rules(shop, owner, payments_input, kw, field):
    with pytest.raises(ValidationFailed) as exc:
        _pay(owner, shop, payments_input(**kw))
    assert field in exc.value.errors
    assert not _log().exists()


def test_t9_deposit_floor_only_applies_when_b_is_on(shop, owner, payments_input):
    row = _pay(
        owner, shop, payments_input(option_b_enabled=False, deposit_min=Decimal("0"), deposit_pct=0)
    )
    assert row.deposit_min == 0 and row.deposit_pct == 0


def test_t9_money_is_quantized(shop, owner, payments_input):
    row = _pay(owner, shop, payments_input(pay_later_limit="199.999"))
    assert row.pay_later_limit == Decimal("200.00")


@pytest.mark.parametrize("amount", ["99999999.995", "100000000", "99999999.999"])
def test_t9_rounding_up_to_the_cap_is_too_large(shop, owner, payments_input, amount):
    with pytest.raises(ValidationFailed) as exc:
        _pay(owner, shop, payments_input(pay_later_limit=amount))
    assert exc.value.errors["pay_later_limit"] == ["The amount is too large."]
    assert _pay(owner, shop, payments_input(pay_later_limit="99999999.994")).pay_later_limit == (
        Decimal("99999999.99")
    )


def test_t9_percent_boundaries(shop, owner, payments_input):
    row = _pay(owner, shop, payments_input(deposit_pct=100))
    _pay(owner, row, payments_input(deposit_pct=0))
    assert ShopSettings.objects.get(pk=1).deposit_pct == 0


def test_t9_warnings_example_and_thresholds(shop, owner, payments_input):
    text = " | ".join(selectors.warnings_for("payments"))
    assert "Example: €60.00 order -> deposit €18.00 - on delivery €42.00" in text
    assert "COD" in text or "cash-on-delivery" in text  # empty list warning
    row = _pay(
        owner,
        shop,
        payments_input(
            deposit_pct=1,
            deposit_min=Decimal("1.00"),
            pay_later_limit=Decimal("1500"),
            cod_caps="50100",
        ),
    )
    text = " | ".join(selectors.warnings_for("payments"))
    assert "deposit €1.00" in text and "under €5.00" in text
    assert "pay-later limit is above €1,000.00" in text
    assert "1 COD CAP is not in the Express list" in text
    assert row.deposit_pct == 1


# --- T11 --------------------------------------------------------------------
def test_t11_cod_and_express_lists_are_independent(shop, owner, payments_input):
    row = _pay(owner, shop, payments_input(cod_caps="50100, 50019"))
    update_shipping(
        actor=owner,
        loaded_at=shop.shipping_updated_at,
        free_shipping_threshold=Decimal("60"),
        methods={},
        express_caps="50122",
    )
    assert selectors.cap_list("cod") == ["50019", "50100"]
    assert selectors.cap_list("express") == ["50122"]
    _pay(owner, row, payments_input(cod_caps="50100"))
    assert selectors.cap_list("cod") == ["50100"] and selectors.cap_list("express") == ["50122"]
    caps = _log("payments").first().data["caps"]
    assert caps == {"cod": {"added": [], "removed": ["50019"]}}
    assert CapZone.objects.filter(kind="cod").count() == 1


# --- T12 --------------------------------------------------------------------
def test_t12_logo_is_reencoded_webp_and_replaced(
    shop, owner, make_upload, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        row = _info(owner, shop, logo=make_upload(size=(1600, 400)))
    assert row.logo.name.startswith("shop/logo/") and row.logo.name.endswith(".webp")
    with row.logo.open("rb") as fh:
        head = fh.read(12)
    assert head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    from PIL import Image

    with Image.open(row.logo.path) as img:
        assert max(img.size) == 800
    first = row.logo.name
    assert _log("shop").latest("id").data["changes"]["logo"] == ["", first]

    with django_capture_on_commit_callbacks(execute=True):
        row2 = _info(owner, row, logo=make_upload())
    assert row2.logo.name != first
    assert not row.logo.storage.exists(first)  # old file deleted after commit
    assert row2.logo.storage.exists(row2.logo.name)

    with django_capture_on_commit_callbacks(execute=True):
        row3 = _info(owner, row2, clear_logo=True)
    assert not row3.logo
    assert not row2.logo.storage.exists(row2.logo.name) if row2.logo else True


def test_t12_old_logo_stays_until_commit(
    shop, owner, make_upload, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        row = _info(owner, shop, logo=make_upload())
    old = row.logo.name
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        _info(owner, row, logo=make_upload())
    assert row.logo.storage.exists(old)
    for cb in callbacks:
        cb()
    assert not row.logo.storage.exists(old)


@pytest.mark.parametrize("kind", ["svg", "oversize", "garbage", "pixels"])
def test_t12_bad_logo_refused(shop, owner, settings, make_upload, kind):
    from django.core.files.uploadedfile import SimpleUploadedFile

    if kind == "svg":
        upload = SimpleUploadedFile("a.svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>')
    elif kind == "oversize":
        settings.PRODUCT_IMAGE_MAX_BYTES = 100
        upload = make_upload(size=(300, 300))
    elif kind == "pixels":
        settings.IMAGE_MAX_PIXELS = 100
        upload = make_upload(size=(50, 50))
    else:
        upload = SimpleUploadedFile("a.png", b"\x89PNG\r\n\x1a\nnot really")
    with pytest.raises(ImageRejectedError) as exc:
        _info(owner, shop, logo=upload)
    assert "logo" in exc.value.errors
    assert not ShopSettings.objects.get(pk=1).logo


def test_t12_logo_file_removed_when_the_transaction_fails(shop, owner, make_upload, tmp_path):
    def boom(*_a):
        raise RuntimeError("hook failed")

    hooks.register_settings_changed(boom)
    with pytest.raises(RuntimeError):
        _info(owner, shop, logo=make_upload())
    folder = tmp_path / "public" / "shop" / "logo"
    assert not folder.exists() or not list(folder.iterdir())
    assert not ShopSettings.objects.get(pk=1).logo


# --- T13 --------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kw", "field"),
    [
        ({"shop_name": " "}, "shop_name"),
        ({"shop_name": "x" * 81}, "shop_name"),
        ({"vat_number": "12345678901"}, "vat_number"),
        ({"address_cap": "5010"}, "address_cap"),
        ({"address_province": "FIR"}, "address_province"),
        ({"phone": "12"}, "phone"),
        ({"email": "nope"}, "email"),
        ({"whatsapp": "1234567"}, "whatsapp"),
        ({"whatsapp": "+39 333 abc"}, "whatsapp"),
        ({"instagram_url": "http://instagram.com/nr"}, "instagram_url"),
        ({"instagram_url": "https://evil.example/instagram.com"}, "instagram_url"),
        ({"facebook_url": "https://instagram.com/nr"}, "facebook_url"),
        ({"facebook_url": "https://facebook.com.evil.test/nr"}, "facebook_url"),
        ({"opening_hours_it": "\n".join(["x"] * 11)}, "opening_hours_it"),
        ({"opening_hours_en": "x" * 501}, "opening_hours_en"),
    ],
)
def test_t13_shop_info_validation(shop, owner, kw, field):
    with pytest.raises(ValidationFailed) as exc:
        _info(owner, shop, **kw)
    assert field in exc.value.errors


def test_t13_optional_fields_may_be_empty(shop, owner):
    row = svc.update_shop_info(
        actor=owner, loaded_at=shop.shop_info_updated_at, shop_name="Only name"
    )
    assert row.shop_name == "Only name" and row.vat_number == ""


def test_d1_warning_when_b_or_c_has_no_way_to_be_used(shop, owner, payments_input):
    d1 = "Options B and C cannot be used"
    ship = selectors.shipping_methods()
    pickup = next(m for m in ship if m.code == "pickup")
    # Pickup is on in the seed: no warning.
    assert not any(d1 in w for w in selectors.warnings_for("payments"))
    pickup.active = False
    pickup.save(update_fields=["active"])
    assert any(d1 in w for w in selectors.warnings_for("payments"))
    assert any(d1 in w for w in selectors.warnings_for("shipping"))
    # Express is on but its CAPs and the COD CAPs do not meet.
    _pay(owner, shop, payments_input(cod_caps="50100"))
    CapZone.objects.create(kind="express", cap="50019")
    assert any(d1 in w for w in selectors.warnings_for("payments"))
    # They meet: usable.
    CapZone.objects.create(kind="express", cap="50100")
    assert not any(d1 in w for w in selectors.warnings_for("payments"))
    # B and C both off: nothing to warn about.
    CapZone.objects.filter(kind="express").delete()
    row = ShopSettings.objects.get(pk=1)
    _pay(owner, row, payments_input(option_b_enabled=False, option_c_enabled=False))
    assert not any(d1 in w for w in selectors.warnings_for("payments"))


def test_cod_cap_warning_uses_the_singular_for_one(shop):
    CapZone.objects.create(kind="cod", cap="50100")
    assert any("1 COD CAP is not" in w for w in selectors.warnings_for("payments"))
    CapZone.objects.create(kind="cod", cap="50101")
    assert any("2 COD CAPs are not" in w for w in selectors.warnings_for("payments"))


# plan-022: Manual confirm
def test_manual_confirm_off_saves_and_logs(shop, owner, payments_input):
    row = _pay(
        owner,
        shop,
        payments_input(
            manual_confirm_enabled=False, option_b_enabled=False, option_c_enabled=False
        ),
    )
    assert (row.manual_confirm_enabled, row.option_b_enabled, row.option_c_enabled) == (
        False,
        False,
        False,
    )
    entry = _log().get()
    assert entry.data["changes"]["manual_confirm_enabled"] == [True, False]


def test_manual_confirm_off_with_b_or_c_on_is_a_field_error(shop, owner, payments_input):
    with pytest.raises(ValidationFailed) as exc:
        _pay(owner, shop, payments_input(manual_confirm_enabled=False))
    assert set(exc.value.errors) == {"option_b_enabled", "option_c_enabled"}
    assert ShopSettings.objects.get(pk=1).manual_confirm_enabled is True


def test_payments_guard_hook_can_refuse_the_save(shop, owner, payments_input):
    from apps.shop import hooks

    def refuse(values):
        raise ValidationFailed(errors={"manual_confirm_enabled": ["no"]})

    saved = list(hooks._payments_guard)
    hooks.register_payments_guard(refuse)
    try:
        with pytest.raises(ValidationFailed):
            _pay(owner, shop, payments_input(deposit_pct=35))
    finally:
        hooks._payments_guard[:] = saved
    assert ShopSettings.objects.get(pk=1).deposit_pct == 30
