"""T10 shipping rules + CAP diff, T10b checkout lock-out (A6)."""

from datetime import time
from decimal import Decimal

import pytest

from apps.audit.models import ActivityLog
from apps.shop import selectors
from apps.shop.errors import ValidationFailed
from apps.shop.models import ShippingMethod, ShopSettings
from apps.shop.services.shipping import MethodInput, update_shipping

pytestmark = pytest.mark.django_db


def _save(owner, shop, *, threshold="60", methods=None, caps=""):
    return update_shipping(
        actor=owner,
        loaded_at=shop.shipping_updated_at,
        free_shipping_threshold=threshold,
        methods=methods or {},
        express_caps=caps,
    )


def _m(name_it="Nome", name_en="", fee="5.90", active=True, cutoff=None) -> MethodInput:
    return MethodInput(name_it=name_it, name_en=name_en, fee=fee, active=active, cutoff_time=cutoff)


def test_t10_fee_threshold_cutoff_and_log(shop, owner):
    row = _save(
        owner,
        shop,
        threshold=None,
        methods={"express": _m("Express", "Express", Decimal("10.90"), True, time(14, 30))},
        caps="50100\n50019",
    )
    assert row.free_shipping_threshold is None
    express = ShippingMethod.objects.get(code="express")
    assert (express.fee, express.cutoff_time) == (Decimal("10.90"), time(14, 30))
    data = ActivityLog.objects.get(action="shop.settings_changed").data
    assert data["section"] == "shipping"
    assert data["changes"] == {"free_shipping_threshold": ["60.00", None]}
    assert data["methods"]["express"]["fee"] == ["9.90", "10.90"]
    assert data["caps"] == {"express": {"added": ["50019", "50100"], "removed": []}}
    assert selectors.cap_list("express") == ["50019", "50100"]


def test_t10_noop_writes_nothing(shop, owner):
    row = _save(owner, shop)
    assert not ActivityLog.objects.filter(action="shop.settings_changed").exists()
    assert row.shipping_updated_at == shop.shipping_updated_at


@pytest.mark.parametrize(
    ("kwargs", "key"),
    [
        ({"threshold": "0"}, "free_shipping_threshold"),
        ({"threshold": "-5"}, "free_shipping_threshold"),
        ({"threshold": "NaN"}, "free_shipping_threshold"),
        ({"threshold": "100000000"}, "free_shipping_threshold"),
        ({"methods": {"standard": _m(fee="-1")}}, "standard.fee"),
        ({"methods": {"standard": _m(fee="abc")}}, "standard.fee"),
        ({"methods": {"standard": _m(name_it=" ")}}, "standard.name_it"),
        ({"methods": {"standard": _m(name_it="x" * 61)}}, "standard.name_it"),
        ({"methods": {"standard": _m(cutoff=time(10, 0))}}, "standard.cutoff_time"),
        ({"methods": {"bogus": _m()}}, "methods"),
        ({"caps": "123"}, "express_caps"),
    ],
)
def test_t10_validation(shop, owner, kwargs, key):
    with pytest.raises(ValidationFailed) as exc:
        _save(owner, shop, **kwargs)
    assert key in exc.value.errors


def test_t10_free_shipping_empty_means_never_and_pickup_fee_zero(shop, owner):
    row = _save(owner, shop, threshold="", methods={"pickup": _m("Ritiro", fee="0")})
    assert row.free_shipping_threshold is None


def test_t10b_a6_checkout_lock_out(shop, owner):
    off_std_pickup = {"standard": _m(active=False), "pickup": _m("Ritiro", fee="0", active=False)}
    # Nothing on at all.
    with pytest.raises(ValidationFailed) as exc:
        _save(owner, shop, methods={**off_std_pickup, "express": _m("E", active=False)})
    assert "methods" in exc.value.errors
    # Express only, but nobody can receive it.
    with pytest.raises(ValidationFailed) as exc:
        _save(owner, shop, methods=off_std_pickup)
    assert "express_caps" in exc.value.errors
    assert ShippingMethod.objects.get(code="standard").active  # nothing was saved
    # Express only with a CAP is fine.
    _save(owner, shop, methods=off_std_pickup, caps="50100")
    assert not ShippingMethod.objects.get(code="standard").active


def test_t10b_warnings(shop, owner):
    assert selectors.warnings_for("shipping") == [
        "Express is on but has no CAPs: it is offered to nobody."
    ]
    _save(owner, shop, caps="50100")
    assert selectors.warnings_for("shipping") == []
    from apps.shop.models import CapZone

    CapZone.objects.create(kind="cod", cap="50019")
    assert any(
        "1 COD CAP is not in the Express list" in w for w in selectors.warnings_for("shipping")
    )
    assert ShopSettings.objects.get(pk=1)
