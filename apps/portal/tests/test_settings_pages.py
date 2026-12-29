"""Shop info, Shipping, Payments and History pages (plan-017 V1-V11, A14, A17)."""

import io
import re
import time
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import translation
from PIL import Image

from apps.audit.models import ActivityLog
from apps.portal import menu
from apps.portal.shopsettings import texts
from apps.shop.models import CapKind, CapZone, ShippingMethod, ShopSettings
from apps.shop.services import settings as settings_service

SHOP, SHIPPING, PAYMENTS = (
    "/portal/settings-shop/",
    "/portal/settings-shipping/",
    "/portal/settings-payments/",
)
PAGES = [SHOP, SHIPPING, PAYMENTS]
HISTORY = [f"/portal/settings-{s}/history/" for s in ("shop", "shipping", "payments")]
PASSWORD = "pw-Str0ng!pass"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)
LOADED_AT = re.compile(r'name="loaded_at"[^>]*value="([^"]*)"')


@pytest.fixture(autouse=True)
def public_media(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "public"), "base_url": "/media/"},
        },
    }


@pytest.fixture(autouse=True)
def seeded(db):
    """The seeded rows (a transactional test elsewhere may have flushed them)."""
    ShopSettings.objects.get_or_create(pk=1)
    for code, fee, sort in (("standard", "5.90", 0), ("express", "9.90", 1), ("pickup", "0.00", 2)):
        ShippingMethod.objects.get_or_create(
            code=code,
            defaults={"name_it": code.title(), "name_en": code.title(), "fee": fee, "sort": sort},
        )


@pytest.fixture
def owner(make_user):
    user = make_user("owner@example.test", "owner")
    user.language = "en"
    user.save(update_fields=["language"])
    return user


@pytest.fixture
def owner_client(client, owner):
    client.force_login(owner)
    return client


def reauth(client) -> None:
    """Pretend the owner typed the password a moment ago."""
    session = client.session
    session["account_authentication_methods_user"] = session["_auth_user_id"]
    session["account_authentication_methods"] = [
        {"method": "password", "at": time.time(), "reauthenticated": True}
    ]
    session.save()


def loaded_at(client, url: str) -> str:
    html = client.get(url).content.decode()
    match = LOADED_AT.search(html) or re.search(r'value="([^"]*)"[^>]*name="loaded_at"', html)
    assert match, "no hidden loaded_at"
    return match.group(1)


def payments_data(stamp: str, **over) -> dict:
    data = {
        "loaded_at": stamp,
        "manual_confirm_enabled": "on",
        "option_b_enabled": "on",
        "option_c_enabled": "on",
        "deposit_pct": "30",
        "deposit_min": "10.00",
        "deposit_full_below": "0.00",
        "pay_later_limit": "150.00",
        "purchase_rates_include_vat": "on",
        "cod_caps": "",
        "ab_expiry_minutes": "30",
        "c_expiry_hours": "48",
        "max_open_unpaid": "3",
        "max_line_qty": "10",
        "max_order_units": "30",
        "refused_deposit_default": "keep",
        "tax_free_min": "70.01",
        "tax_free_operators": "Global Blue\nPlanet",
    }
    data.update(over)
    return {k: v for k, v in data.items() if v is not None}


def shipping_data(stamp: str, **over) -> dict:
    data = {"loaded_at": stamp, "free_shipping_threshold": "60.00", "express_caps": ""}
    for m in ShippingMethod.objects.all():
        data[f"{m.code}-name_it"] = m.name_it
        data[f"{m.code}-name_en"] = m.name_en
        data[f"{m.code}-fee"] = f"{m.fee:.2f}"
        data[f"{m.code}-active"] = "on"
        data[f"{m.code}-cost_to_shop"] = f"{m.cost_to_shop:.2f}"
        data[f"{m.code}-carrier"] = m.carrier
    data.update(over)
    return {k: v for k, v in data.items() if v is not None}


def shop_data(stamp: str, **over) -> dict:
    data = {
        "loaded_at": stamp,
        "shop_name": "NR Gift Shop",
        "legal_name": "",
        "vat_number": "",
        "address_street": "Via Roma 1",
        "address_cap": "50100",
        "address_city": "Firenze",
        "address_province": "fi",
        "phone": "+39 055 123456",
        "email": "Info@Example.test",
        "opening_hours_it": "Lun-Sab 9-19",
        "opening_hours_en": "Mon-Sat 9-7",
    }
    data.update(over)
    return data


def png(side: int = 60) -> SimpleUploadedFile:
    buf = io.BytesIO()
    Image.new("RGB", (side, side), (200, 30, 30)).save(buf, format="PNG")
    return SimpleUploadedFile("logo.png", buf.getvalue(), content_type="image/png")


# V1 role matrix
@pytest.mark.parametrize("url", PAGES + HISTORY)
def test_anonymous_goes_to_login(client, url):
    response = client.get(url)
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/login/")


@pytest.mark.parametrize("url", PAGES + HISTORY)
@pytest.mark.parametrize("role", ["customer", "staff"])
def test_customer_and_staff_get_403(client, make_user, url, role):
    client.force_login(make_user(f"{role}@example.test", role))
    assert client.get(url).status_code == 403


@pytest.mark.parametrize("url", PAGES + HISTORY)
def test_owner_gets_200(owner_client, url):
    assert owner_client.get(url).status_code == 200


@pytest.mark.parametrize("url", [SHOP, SHIPPING, PAYMENTS])
@pytest.mark.parametrize("role", ["customer", "staff"])
def test_post_is_403_for_others(client, make_user, url, role):
    client.force_login(make_user(f"{role}@example.test", role))
    assert client.post(url, {}).status_code == 403
    assert ShopSettings.objects.get(pk=1).deposit_pct == 30


def test_unknown_history_section_is_404(owner_client):
    assert owner_client.get("/portal/settings-nope/history/").status_code == 404


# V2 loaded_at
@pytest.mark.parametrize(
    ("url", "stamp"),
    [
        (SHOP, "shop_info_updated_at"),
        (SHIPPING, "shipping_updated_at"),
        (PAYMENTS, "payments_updated_at"),
    ],
)
def test_loaded_at_is_full_precision(owner_client, url, stamp):
    assert (
        loaded_at(owner_client, url) == getattr(ShopSettings.objects.get(pk=1), stamp).isoformat()
    )


# V3 valid POST saves
def test_payments_save(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        PAYMENTS,
        payments_data(
            loaded_at(owner_client, PAYMENTS), deposit_pct="35%", cod_caps="50100, 50122\n50100"
        ),
    )
    assert response.status_code == 302
    row = ShopSettings.objects.get(pk=1)
    assert row.deposit_pct == 35
    assert list(
        CapZone.objects.filter(kind=CapKind.COD).values_list("cap", flat=True).order_by("cap")
    ) == [
        "50100",
        "50122",
    ]
    page = owner_client.get(PAYMENTS)
    assert "Saved." in page.content.decode()
    assert "50100\n50122" in page.content.decode()


def test_second_identical_save_says_nothing_changed(owner_client):
    reauth(owner_client)
    owner_client.post(PAYMENTS, payments_data(loaded_at(owner_client, PAYMENTS), deposit_pct="35"))
    owner_client.get(PAYMENTS)  # consume the flash
    owner_client.post(PAYMENTS, payments_data(loaded_at(owner_client, PAYMENTS), deposit_pct="35"))
    assert "Nothing changed." in owner_client.get(PAYMENTS).content.decode()
    assert ActivityLog.objects.filter(action="shop.settings_changed").count() == 1


def test_shipping_save_with_italian_money(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        SHIPPING,
        shipping_data(
            loaded_at(owner_client, SHIPPING),
            **{
                "express-fee": "10,90",
                "express_caps": "50100 50101",
                "express-cutoff_time": "16:30",
            },
        ),
    )
    assert response.status_code == 302
    express = ShippingMethod.objects.get(code="express")
    assert express.fee == Decimal("10.90")
    assert express.cutoff_time.strftime("%H:%M") == "16:30"
    assert CapZone.objects.filter(kind=CapKind.EXPRESS).count() == 2
    assert 'value="10.90"' in owner_client.get(SHIPPING).content.decode()


def test_shop_info_save_normalises(owner_client):
    response = owner_client.post(SHOP, shop_data(loaded_at(owner_client, SHOP)))
    assert response.status_code == 302
    row = ShopSettings.objects.get(pk=1)
    assert (row.address_province, row.email, row.phone) == (
        "FI",
        "info@example.test",
        "+39055123456",
    )


def test_shop_info_social_round_trip(owner_client):
    response = owner_client.post(
        SHOP,
        shop_data(
            loaded_at(owner_client, SHOP),
            whatsapp="+39 333 123 4567",
            instagram_url="https://instagram.com/nrgift",
            facebook_url="https://www.facebook.com/nrgift",
        ),
    )
    assert response.status_code == 302
    row = ShopSettings.objects.get(pk=1)
    assert row.whatsapp == "+393331234567"
    page = owner_client.get(SHOP).content.decode()
    assert "+393331234567" in page
    assert "https://instagram.com/nrgift" in page
    assert "https://www.facebook.com/nrgift" in page


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("whatsapp", "123"),
        ("instagram_url", "http://instagram.com/nr"),
        ("facebook_url", "https://example.com/nr"),
    ],
)
def test_shop_info_social_refused_next_to_the_field(owner_client, field, value):
    response = owner_client.post(SHOP, shop_data(loaded_at(owner_client, SHOP), **{field: value}))
    assert response.status_code == 422
    assert ShopSettings.objects.get(pk=1).whatsapp == ""


# V4 ambiguous money
def test_ambiguous_money_is_422_next_to_the_field(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        PAYMENTS, payments_data(loaded_at(owner_client, PAYMENTS), deposit_min="1,240")
    )
    assert response.status_code == 422
    html = response.content.decode()
    assert 'class="err"' in html
    assert "Write decimals with a point" in html
    assert ShopSettings.objects.get(pk=1).deposit_min == Decimal("10.00")


def test_service_error_shows_under_the_field(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        PAYMENTS, payments_data(loaded_at(owner_client, PAYMENTS), deposit_min="0", deposit_pct="0")
    )
    assert response.status_code == 422
    assert "minimum deposit is at least 1.00" in response.content.decode()


def test_shipping_field_error_maps_to_method_field(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        SHIPPING, shipping_data(loaded_at(owner_client, SHIPPING), **{"standard-name_it": ""})
    )
    assert response.status_code == 422
    assert response.content.decode().count('class="err"') >= 1


def test_bad_cap_list_is_422(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        SHIPPING, shipping_data(loaded_at(owner_client, SHIPPING), express_caps="50100 abc")
    )
    assert response.status_code == 422
    assert "abc" in response.content.decode()
    assert not CapZone.objects.exists()


def test_percent_over_100_is_422(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        PAYMENTS, payments_data(loaded_at(owner_client, PAYMENTS), deposit_pct="101")
    )
    assert response.status_code == 422


def test_service_error_without_a_field_is_shown(owner_client):
    reauth(owner_client)
    data = shipping_data(loaded_at(owner_client, SHIPPING))
    for code in ("standard", "express", "pickup"):
        data.pop(f"{code}-active")
    response = owner_client.post(SHIPPING, data)
    assert response.status_code == 422
    html = response.content.decode()
    assert "Turn on at least one shipping method." in html
    assert 'role="alert"' in html
    assert ShippingMethod.objects.filter(active=False).count() == 0


# V5 stale
def test_stale_save_is_409_and_keeps_typed_values(owner_client, owner):
    reauth(owner_client)
    stamp = loaded_at(owner_client, PAYMENTS)
    from apps.shop.services.settings import PaymentsInput

    row = ShopSettings.objects.get(pk=1)
    settings_service.update_payments(
        actor=owner,
        loaded_at=row.payments_updated_at,
        data=PaymentsInput(
            option_b_enabled=True,
            option_c_enabled=True,
            deposit_pct=40,
            deposit_min=Decimal("10"),
            deposit_full_below=Decimal("0"),
            pay_later_limit=Decimal("150"),
            purchase_rates_include_vat=True,
            cod_caps="",
        ),
    )
    response = owner_client.post(PAYMENTS, payments_data(stamp, deposit_pct="55"))
    assert response.status_code == 409
    html = response.content.decode()
    assert "changed by someone else" in html
    assert 'value="55"' in html
    assert ShopSettings.objects.get(pk=1).deposit_pct == 40


def test_saving_shipping_does_not_make_payments_stale(owner_client):
    reauth(owner_client)
    pay_stamp = loaded_at(owner_client, PAYMENTS)
    owner_client.post(
        SHIPPING, shipping_data(loaded_at(owner_client, SHIPPING), free_shipping_threshold="70")
    )
    assert (
        owner_client.post(PAYMENTS, payments_data(pay_stamp, deposit_pct="31")).status_code == 302
    )


# V6 missing loaded_at
@pytest.mark.parametrize("stamp", [None, "", "garbage", "2026-12-11T10:00:00"])
def test_bad_loaded_at_is_422(owner_client, stamp):
    reauth(owner_client)
    data = payments_data("x", loaded_at=stamp)
    response = owner_client.post(PAYMENTS, data)
    assert response.status_code == 422
    assert "Reload the page and try again." in response.content.decode()
    assert ShopSettings.objects.get(pk=1).deposit_pct == 30


# V7 logo
def test_logo_upload_and_remove(owner_client):
    data = shop_data(loaded_at(owner_client, SHOP), logo=png())
    assert owner_client.post(SHOP, data).status_code == 302
    row = ShopSettings.objects.get(pk=1)
    assert row.logo.name.startswith("shop/logo/")
    assert row.logo.name.endswith(".webp")
    assert 'class="p-imgprev" src="/media/shop/logo/' in owner_client.get(SHOP).content.decode()
    data = shop_data(loaded_at(owner_client, SHOP), clear_logo="on")
    assert owner_client.post(SHOP, data).status_code == 302
    assert not ShopSettings.objects.get(pk=1).logo


def test_svg_logo_is_refused(owner_client):
    svg = SimpleUploadedFile(
        "x.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", content_type="image/svg+xml"
    )
    response = owner_client.post(SHOP, shop_data(loaded_at(owner_client, SHOP), logo=svg))
    assert response.status_code == 422
    assert "Only JPEG, PNG, GIF and WebP" in response.content.decode()
    assert not ShopSettings.objects.get(pk=1).logo


def test_bad_vat_number_is_422(owner_client):
    response = owner_client.post(
        SHOP, shop_data(loaded_at(owner_client, SHOP), vat_number="12345678901")
    )
    assert response.status_code == 422
    assert "check digit" in response.content.decode()


# V8 menu
def test_menu_links_are_real_and_hidden_from_staff(client, make_user):
    for key in ("settings-shop", "settings-shipping", "settings-payments"):
        item = next(i for i in menu.all_items() if i.key == key)
        assert item.path == f"/portal/{key}/"
    client.force_login(make_user("o@example.test", "owner"))
    html = client.get("/portal/").content.decode()
    for url in PAGES:
        assert f'href="{url}"' in html
    client.force_login(make_user("s@example.test", "staff"))
    html = client.get("/portal/").content.decode()
    for url in PAGES:
        assert f'href="{url}"' not in html


def test_tabs_link_users_through_the_menu_item(owner_client):
    html = owner_client.get(SHOP).content.decode()
    assert "st-tabs p-settabs" in html
    assert 'href="/portal/users/"' in html
    for url in PAGES:
        assert f'href="{url}"' in html


# V9 CSP
@pytest.mark.parametrize("url", PAGES + HISTORY)
def test_no_inline_code(owner_client, url):
    html = owner_client.get(url).content.decode()
    assert not INLINE_SCRIPT.search(html)
    assert not STYLE_ATTR.search(html)
    assert "hx-on" not in html
    assert "onclick=" not in html


# keyboards and form wiring
def test_field_attributes_follow_the_keyboard_rules(owner_client):
    pay = owner_client.get(PAYMENTS).content.decode()
    assert re.search(r'name="deposit_min"[^>]*inputmode="decimal"', pay) or re.search(
        r'inputmode="decimal"[^>]*name="deposit_min"', pay
    )
    assert re.search(r'<textarea[^>]*name="cod_caps"[^>]*>', pay)
    textarea = re.search(r"<textarea[^>]*name=\"cod_caps\"[^>]*>", pay).group(0)
    assert "inputmode" not in textarea
    assert 'autocapitalize="off"' in textarea
    assert "one per line or comma-separated" in pay.lower()
    assert 'action="/portal/settings-payments/"' in pay
    assert 'form="settings-form"' in pay
    ship = owner_client.get(SHIPPING).content.decode()
    assert 'type="time"' in ship
    info = owner_client.get(SHOP).content.decode()
    assert 'type="tel"' in info
    assert 'type="email"' in info
    assert 'enctype="multipart/form-data"' in info


def test_warnings_are_shown(owner_client):
    html = owner_client.get(PAYMENTS).content.decode()
    assert "Example: €60.00 order" in html
    html = owner_client.get(SHIPPING).content.decode()
    assert "Express is on but has no CAPs" in html


def test_warnings_are_translated():
    with translation.override("it"):
        assert texts.translate(
            "Express is on but has no CAPs: it is offered to nobody."
        ).startswith("Express è attivo")
        out = texts.translate("Example: €60.00 order -> deposit €18.00 - on delivery €42.00")
        assert out == "Esempio: ordine da €60.00 -> acconto €18.00 - alla consegna €42.00"
        assert texts.translate("At most 80 characters.") == "Al massimo 80 caratteri."
    assert texts.translate("Something else") == "Something else"


# V10 queries
QUERY_CAPS = {SHOP: 9, SHIPPING: 10, PAYMENTS: 10, **dict.fromkeys(HISTORY, 6)}


@pytest.mark.parametrize("url", PAGES + HISTORY)
def test_get_query_counts_are_fixed(owner_client, django_assert_max_num_queries, url):
    owner_client.get(url)  # warm caches (content types, session)
    with django_assert_max_num_queries(QUERY_CAPS[url]):
        owner_client.get(url)


@pytest.mark.parametrize(("url", "cap"), [(PAYMENTS, 5), (SHIPPING, 6)])
def test_domain_queries_of_the_form_pages(owner_client, url, cap):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    owner_client.get(url)
    with CaptureQueriesContext(connection) as ctx:
        owner_client.get(url)
    domain = [q for q in ctx if "shop_" in q["sql"]]
    assert len(domain) <= cap, [q["sql"][:80] for q in domain]


def test_history_queries_do_not_grow(owner_client, owner, django_assert_max_num_queries):
    for i in range(6):
        stamp = ShopSettings.objects.get(pk=1).shop_info_updated_at
        settings_service.update_shop_info(actor=owner, loaded_at=stamp, shop_name=f"Shop {i}")
    owner_client.get(HISTORY[0])
    with django_assert_max_num_queries(8):
        response = owner_client.get(HISTORY[0])
    assert response.content.decode().count('class="ph-item') >= 6  # the timeline (owner 2026-12-29)


# V11 history
def test_history_shows_old_and_new(owner_client):
    reauth(owner_client)
    owner_client.post(
        PAYMENTS,
        payments_data(loaded_at(owner_client, PAYMENTS), deposit_pct="35", cod_caps="50100"),
    )
    html = owner_client.get(HISTORY[2]).content.decode()
    assert "30 → 35" in html
    assert "Deposit (%)" in html
    assert "added 50100" in html
    assert "Owner" in html or "owner" in html
    assert "30 → 35" not in owner_client.get(HISTORY[1]).content.decode()


def test_history_empty_state(owner_client):
    assert "No changes yet." in owner_client.get(HISTORY[1]).content.decode()


# A14 / A17 re-authentication
def test_payments_post_without_recent_reauth_redirects_and_replays(owner_client):
    stamp = loaded_at(owner_client, PAYMENTS)
    response = owner_client.post(PAYMENTS, payments_data(stamp, deposit_pct="35"))
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/reauthenticate/")
    assert "next=/portal/settings-payments/" in response["Location"].replace("%2F", "/")
    assert ShopSettings.objects.get(pk=1).deposit_pct == 30
    done = owner_client.post(response["Location"], {"password": PASSWORD})
    assert done.status_code == 302
    assert ShopSettings.objects.get(pk=1).deposit_pct == 35
    assert ActivityLog.objects.filter(action="shop.settings_changed").count() == 1


def test_abandoned_reauth_does_not_replay_after_the_page_was_opened(owner_client):
    stamp = loaded_at(owner_client, PAYMENTS)
    response = owner_client.post(PAYMENTS, payments_data(stamp, deposit_pct="35"))
    assert response["Location"].startswith("/accounts/reauthenticate/")
    assert owner_client.get(PAYMENTS).status_code == 200  # the owner walked away and came back
    done = owner_client.post(response["Location"], {"password": PASSWORD})
    assert done.status_code == 302
    assert ShopSettings.objects.get(pk=1).deposit_pct == 30
    assert not ActivityLog.objects.filter(action="shop.settings_changed").exists()


def test_shipping_post_without_recent_reauth_redirects(owner_client):
    response = owner_client.post(
        SHIPPING, shipping_data(loaded_at(owner_client, SHIPPING), free_shipping_threshold="75")
    )
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/reauthenticate/")
    assert ShopSettings.objects.get(pk=1).free_shipping_threshold == Decimal("60.00")


def test_get_pages_need_no_reauth(owner_client):
    assert owner_client.get(PAYMENTS).status_code == 200
    assert owner_client.get(SHIPPING).status_code == 200


def test_shop_info_post_needs_no_reauth(owner_client):
    response = owner_client.post(SHOP, shop_data(loaded_at(owner_client, SHOP)))
    assert response.status_code == 302
    assert response["Location"] == SHOP


def test_pages_render_in_english_even_for_an_italian_user(client, make_user):
    user = make_user("it-owner@example.test", "owner")  # stored language is Italian
    assert user.language == "it"
    client.force_login(user)
    html = client.get(PAYMENTS).content.decode()
    assert "Deposit" in html and "Acconto" not in html
    assert "Example: €60.00 order" in html
    assert "Changes apply to new orders only." in html
    shipping = client.get(SHIPPING).content.decode()
    assert "Express is on but has no CAP" in shipping


# plan-005 fields
def test_payments_page_saves_the_order_limits_and_logs_one_row(owner_client):
    reauth(owner_client)
    stamp = loaded_at(owner_client, PAYMENTS)
    response = owner_client.post(
        PAYMENTS,
        payments_data(
            stamp,
            ab_expiry_minutes="45",
            c_expiry_hours="24",
            max_open_unpaid="2",
            max_line_qty="5",
            max_order_units="12",
            refused_deposit_default="refund",
        ),
    )
    assert response.status_code == 302
    row = ShopSettings.objects.get(pk=1)
    assert (row.ab_expiry_minutes, row.c_expiry_hours, row.max_open_unpaid) == (45, 24, 2)
    assert (row.max_line_qty, row.max_order_units, row.refused_deposit_default) == (5, 12, "refund")
    entries = ActivityLog.objects.filter(action="shop.settings_changed", data__section="payments")
    assert entries.count() == 1
    history = owner_client.get(HISTORY[2]).content.decode()
    assert "Open unpaid orders per customer: 3 → 2" in history


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ab_expiry_minutes", "14"),
        ("ab_expiry_minutes", "121"),
        ("c_expiry_hours", "0"),
        ("c_expiry_hours", "169"),
        ("max_open_unpaid", "11"),
        ("max_line_qty", "100"),
        ("max_order_units", "1000"),
        ("refused_deposit_default", "burn"),
    ],
)
def test_payments_page_refuses_out_of_range_limits(owner_client, field, value):
    reauth(owner_client)
    stamp = loaded_at(owner_client, PAYMENTS)
    response = owner_client.post(PAYMENTS, payments_data(stamp, **{field: value}))
    assert response.status_code == 422
    assert ShopSettings.objects.get(pk=1).max_open_unpaid == 3


def test_shipping_page_saves_cost_to_shop_and_carrier(owner_client):
    reauth(owner_client)
    stamp = loaded_at(owner_client, SHIPPING)
    response = owner_client.post(
        SHIPPING,
        shipping_data(stamp, **{"standard-cost_to_shop": "4.20", "standard-carrier": "sendcloud"}),
    )
    assert response.status_code == 302
    standard = ShippingMethod.objects.get(code="standard")
    assert (standard.cost_to_shop, standard.carrier) == (Decimal("4.20"), "sendcloud")
    page = owner_client.get(SHIPPING).content.decode()
    assert 'value="4.20"' in page


def test_shipping_page_refuses_a_negative_cost_and_unknown_carrier(owner_client):
    reauth(owner_client)
    stamp = loaded_at(owner_client, SHIPPING)
    bad = owner_client.post(SHIPPING, shipping_data(stamp, **{"standard-cost_to_shop": "-1"}))
    assert bad.status_code == 422
    bad = owner_client.post(SHIPPING, shipping_data(stamp, **{"standard-carrier": "pigeon"}))
    assert bad.status_code == 422


@pytest.mark.parametrize("url", [PAYMENTS, SHIPPING])
def test_staff_never_sees_the_order_limits_or_the_shop_cost(client, make_user, url):
    client.force_login(make_user("s2@example.test", "staff"))
    assert client.get(url).status_code == 403
    assert client.post(url, {"standard-cost_to_shop": "1.00"}).status_code == 403


# plan-022: the Manual confirm switch
def test_payments_page_shows_the_switch_above_b_and_c(owner_client):
    html = owner_client.get(PAYMENTS).content.decode()
    assert "Manual confirm (deposit / pay later)" in html
    assert "Off: an order is confirmed only when the full online payment arrives." in html
    assert html.index("manual_confirm_enabled") < html.index("option_b_enabled")


def test_switch_off_turns_b_and_c_off_even_when_posted_on(owner_client):
    reauth(owner_client)
    stamp = loaded_at(owner_client, PAYMENTS)
    response = owner_client.post(PAYMENTS, payments_data(stamp, manual_confirm_enabled=None))
    assert response.status_code == 302
    row = ShopSettings.objects.get(pk=1)
    assert (row.manual_confirm_enabled, row.option_b_enabled, row.option_c_enabled) == (
        False,
        False,
        False,
    )
    entry = ActivityLog.objects.filter(data__section="payments").latest("id")
    assert entry.data["changes"]["manual_confirm_enabled"] == [True, False]


def test_b_and_c_render_disabled_while_the_switch_is_off(owner_client):
    ShopSettings.objects.filter(pk=1).update(
        manual_confirm_enabled=False, option_b_enabled=False, option_c_enabled=False
    )
    html = owner_client.get(PAYMENTS).content.decode()
    for name in ("option_b_enabled", "option_c_enabled"):
        tag = re.search(rf'<input[^>]*name="{name}"[^>]*>', html).group(0)
        assert "disabled" in tag
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


def test_turning_off_is_refused_with_a_link_while_c_orders_wait(owner_client, monkeypatch):
    from apps.shop import hooks
    from apps.shop.errors import ValidationFailed

    def refuse(values):
        if not values["manual_confirm_enabled"]:
            raise ValidationFailed(
                errors={"manual_confirm_enabled": ["2 deposit or pay-later orders still wait."]}
            )

    saved = list(hooks._payments_guard)
    hooks._payments_guard[:] = [refuse]
    try:
        reauth(owner_client)
        stamp = loaded_at(owner_client, PAYMENTS)
        response = owner_client.post(PAYMENTS, payments_data(stamp, manual_confirm_enabled=None))
    finally:
        hooks._payments_guard[:] = saved
    assert response.status_code == 422
    html = response.content.decode()
    assert "2 deposit or pay-later orders still wait." in html
    assert "/portal/orders/?f=bc_new" in html
    assert ShopSettings.objects.get(pk=1).manual_confirm_enabled is True


def test_history_opens_in_the_dialog(owner_client, owner):
    """Owner 2026-12-29: History opens in the dialog from the settings header."""
    stamp = ShopSettings.objects.get(pk=1).shop_info_updated_at
    settings_service.update_shop_info(actor=owner, loaded_at=stamp, shop_name="Shop X")
    page = owner_client.get(SHOP).content.decode()
    assert f'hx-get="{HISTORY[0]}?modal=1"' in page and 'id="pe-modal"' in page
    assert 'data-pe-form="settings-form"' in page
    html = owner_client.get(HISTORY[0] + "?modal=1", HTTP_HX_REQUEST="true").content.decode()
    assert "<html" not in html and 'id="pe-modal-title"' in html and 'class="ph-item' in html


HELP = {s: f"/portal/settings-{s}/help/" for s in ("shipping", "payments")}


@pytest.mark.parametrize("section", ["shipping", "payments"])
def test_help_opens_in_the_dialog_in_three_languages(owner_client, section):
    """Owner 2026-12-29: a Help button before History opens the page's guide in the dialog, with an
    EN / BN / IT switch; English shows first, the other panels are hidden until picked."""
    page = owner_client.get(f"/portal/settings-{section}/").content.decode()
    assert f'hx-get="{HELP[section]}?modal=1"' in page
    assert page.index(HELP[section]) < page.index(f"/portal/settings-{section}/history/")
    html = owner_client.get(HELP[section] + "?modal=1", HTTP_HX_REQUEST="true").content.decode()
    assert "<html" not in html and 'id="pe-modal-title"' in html and "data-help" in html
    for code in ("en", "bn", "it"):
        assert f'data-help-lang="{code}"' in html and f'data-help-panel="{code}"' in html
    assert 'data-help-panel="en">' in html and 'data-help-panel="bn" hidden' in html
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)
    full = owner_client.get(HELP[section]).content.decode()  # a direct load is a whole page
    assert "<html" in full and "data-help" in full


def test_help_only_where_a_guide_is_written(owner_client):
    assert "/portal/settings-shop/help/" not in owner_client.get(SHOP).content.decode()
    assert owner_client.get("/portal/settings-shop/help/").status_code == 404


def test_help_is_owner_only(client, make_user):
    client.force_login(make_user("help-staff@example.test", "staff"))
    response = client.get(HELP["payments"] + "?modal=1", HTTP_HX_REQUEST="true")
    assert response.status_code in (302, 403, 404)


def _labels(form) -> set[str]:
    return {str(f.label) for f in form.fields.values() if f.label and not f.widget.is_hidden}


def test_help_names_every_field_in_every_language(owner_client):
    """The guide must not fall behind the page: each field label of Shipping and Payments is
    written (as on the screen, English) in the English, Bangla and Italian guide."""
    from django.template.loader import render_to_string

    from apps.portal.shopsettings.forms import PaymentsForm, ShippingForm
    from apps.shop import selectors as shop_selectors

    row = ShopSettings.objects.get(pk=1)
    forms = {
        "shipping": ShippingForm(row=row, methods=shop_selectors.shipping_methods()),
        "payments": PaymentsForm(row=row),
    }
    for section, form in forms.items():
        with translation.override("en"):  # the portal's screen language (D0012)
            labels = _labels(form)
        assert labels
        for lang in ("en", "bn", "it"):
            text = render_to_string(f"portal/settings/help/{section}_{lang}.html")
            missing = sorted(lab for lab in labels if lab not in text)
            assert not missing, f"{section}_{lang}.html does not explain: {missing}"
