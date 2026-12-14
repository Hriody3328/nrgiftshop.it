"""Every English message the shop services emit on an error path has an Italian translation."""

from datetime import time
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import translation

from apps.portal.shopsettings import texts
from apps.shop import selectors
from apps.shop.errors import (
    ImageRejectedError,
    PermissionDeniedError,
    StaleEditError,
    ValidationFailed,
)
from apps.shop.models import CapZone, ShippingMethod, ShopSettings
from apps.shop.services import settings as settings_service
from apps.shop.services.shipping import MethodInput, update_shipping

pytestmark = pytest.mark.django_db

INFO = {
    "shop_name": "NR Gift Shop",
    "legal_name": "",
    "vat_number": "",
    "address_street": "Via Roma 1",
    "address_cap": "50100",
    "address_city": "Firenze",
    "address_province": "FI",
    "phone": "055 123456",
    "email": "info@example.test",
    "opening_hours_it": "Lun-Sab 9-19",
    "opening_hours_en": "Mon-Sat 9-19",
}


def _messages(exc: Exception) -> list[str]:
    if isinstance(exc, ValidationFailed | ImageRejectedError):
        return [m for msgs in exc.errors.values() for m in msgs]
    return [str(exc)]


def _collect(call) -> list[str]:
    try:
        call()
    except (ValidationFailed, ImageRejectedError, StaleEditError, PermissionDeniedError) as exc:
        return _messages(exc)
    raise AssertionError("the call should have failed")


def _pay_input(**kw) -> settings_service.PaymentsInput:
    base = {
        "option_b_enabled": True,
        "option_c_enabled": True,
        "deposit_pct": 30,
        "deposit_min": Decimal("10"),
        "deposit_full_below": Decimal("0"),
        "pay_later_limit": Decimal("150"),
        "purchase_rates_include_vat": True,
        "cod_caps": "",
    }
    return settings_service.PaymentsInput(**{**base, **kw})


def test_every_error_message_is_translated(make_user):
    owner = make_user("owner@example.test", "owner")
    row = ShopSettings.objects.get(pk=1)
    seen: list[str] = []

    def info(**kw):
        return lambda: settings_service.update_shop_info(
            actor=owner, loaded_at=row.shop_info_updated_at, **{**INFO, **kw}
        )

    def pay(**kw):
        return lambda: settings_service.update_payments(
            actor=owner, loaded_at=row.payments_updated_at, data=_pay_input(**kw)
        )

    def ship(methods=None, caps="", threshold=Decimal("60")):
        return lambda: update_shipping(
            actor=owner,
            loaded_at=row.shipping_updated_at,
            free_shipping_threshold=threshold,
            methods=methods or {},
            express_caps=caps,
        )

    def _m(**kw):
        base = {"name_it": "Nome", "name_en": "Name", "fee": "1", "active": True}
        return MethodInput(**{**base, **kw})

    calls = [
        info(shop_name=""),
        info(shop_name="x" * 500),
        info(opening_hours_it="\n".join("l" for _ in range(30))),
        info(address_street="a\nb"),
        info(address_cap="12"),
        info(address_province="F"),
        info(email="nope"),
        info(email="a" * 300 + "@example.test"),
        info(vat_number="123"),
        info(vat_number="12345678901"),
        info(phone="abc"),
        info(logo=SimpleUploadedFile("x.svg", b"<svg/>", content_type="image/svg+xml")),
        info(logo=SimpleUploadedFile("x.png", b"not an image")),
        info(logo=SimpleUploadedFile("x.png", b"")),
        pay(deposit_pct=101),
        pay(deposit_min=""),
        pay(deposit_min="abc"),
        pay(deposit_min=Decimal("-1")),
        pay(pay_later_limit=Decimal("0")),
        pay(deposit_min=Decimal("0.5")),
        pay(deposit_min=Decimal(10**8)),
        pay(cod_caps="abc"),
        pay(cod_caps=" ".join(f"{50000 + i}" for i in range(2000))),
        pay(option_a_enabled=False),
        ship(threshold=Decimal("-2")),
        ship(methods={"nope": _m()}),
        ship(methods={"standard": _m(name_it="", cutoff_time=time(9))}),
        ship(
            methods={
                "standard": _m(active=False),
                "express": _m(active=False),
                "pickup": _m(active=False),
            }
        ),
        ship(methods={"standard": _m(active=False), "pickup": _m(active=False)}),
    ]  # PermissionDeniedError is never shown: the view turns it into a 403
    for call in calls:
        seen.extend(_collect(call))
    # Stale save.
    settings_service.update_payments(
        actor=owner, loaded_at=row.payments_updated_at, data=_pay_input(deposit_pct=31)
    )
    seen.extend(_collect(pay(deposit_pct=32)))
    # Warnings of every page.
    CapZone.objects.create(kind="cod", cap="50100")
    ShippingMethod.objects.filter(code="pickup").update(active=False)
    for section in ("shipping", "payments"):
        seen.extend(selectors.warnings_for(section))
    ShopSettings.objects.filter(pk=1).update(
        deposit_pct=1, deposit_min=Decimal("1"), pay_later_limit=Decimal("5000")
    )
    seen.extend(selectors.warnings_for("payments"))
    CapZone.objects.create(kind="cod", cap="50101")
    seen.extend(selectors.warnings_for("shipping"))

    assert len(set(seen)) > 15
    with translation.override("it"):
        untranslated = sorted({m for m in seen if texts.translate(m) == m})
    assert untranslated == []


def test_order_limit_messages_and_labels_have_italian():
    from django.utils.translation import gettext, override

    from apps.portal.shopsettings import texts

    with override("it"):
        assert texts.translate("Enter a whole number from 15 to 120.") == (
            "Inserisci un numero intero da 15 a 120."
        )
        assert texts.translate("Choose keep or refund.") == "Scegli se trattenere o rimborsare."
        for msgid in (
            "Open unpaid orders per customer",
            "Cost to the shop (€)",
            "Carrier",
            "Order limits",
            "Deposit when a delivery is refused",
        ):
            assert gettext(msgid) != msgid
