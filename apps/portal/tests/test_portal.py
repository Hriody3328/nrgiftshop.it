import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import NoReverseMatch, reverse

from apps.portal import menu

BASE = Path(settings.BASE_DIR)
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)

SECTION_ITEMS = [i for i in menu.all_items() if not i.path]


def login(client, make_user, role, email=None):
    user = make_user(email or f"{role}@example.it", role)
    client.force_login(user)
    return user


# T04 (portal part)
def test_portal_anonymous_goes_to_login(client):
    response = client.get("/portal/")
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("account_login"))


@pytest.mark.django_db
def test_portal_customer_gets_403_page(client, make_user):
    login(client, make_user, "customer")
    response = client.get("/portal/")
    assert response.status_code == 403
    assert (
        "Not allowed" in response.content.decode() or "Non consentito" in response.content.decode()
    )
    assert 'class="auth-card"' in response.content.decode()  # portal layout, no staff menu
    assert 'class="p-bottom"' not in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["staff", "owner"])
def test_portal_home_ok_for_staff_and_owner(client, make_user, role):
    login(client, make_user, role)
    response = client.get("/portal/")
    assert response.status_code == 200
    html = response.content.decode()
    assert 'class="p-bottom"' in html
    assert 'class="p-side"' in html


# T05
@pytest.mark.django_db
def test_menu_items_hidden_by_role(client, make_user):
    login(client, make_user, "staff")
    html = client.get("/portal/").content.decode()
    assert "/portal/orders/" in html
    assert "/portal/telegram/" in html
    for item in SECTION_ITEMS:
        if item.roles == menu.OWNER_ONLY:
            assert f'href="{item.url}"' not in html, item.key
    assert 'href="/portal/settings-payments/"' not in html
    assert 'href="/portal/reports/price-changes/"' not in html


@pytest.mark.django_db
def test_owner_sees_owner_only_items(client, make_user):
    login(client, make_user, "owner")
    html = client.get("/portal/").content.decode()
    assert 'href="/portal/settings-payments/"' in html
    assert 'href="/portal/reports/price-changes/"' in html


# plan-015 C1: an item whose page is not built yet ("coming soon") stays out of the menu
UNBUILT = [i for i in menu.all_items() if not i.path]


def test_the_unbuilt_items_are_the_ones_with_a_coming_soon_page():
    keys = {i.key for i in UNBUILT}
    assert {"reviews", "ai-chat", "reports-sales", "reports-profit"} <= keys
    assert all(not i.built for i in UNBUILT)
    assert all(i.built for i in menu.all_items() if i.path)


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["owner", "staff"])
def test_unbuilt_items_are_not_in_the_menu(client, make_user, role):
    login(client, make_user, role)
    html = client.get("/portal/").content.decode()
    for item in UNBUILT:
        assert f'href="{item.url}"' not in html, item.key
    shown = {i.key for g in menu.groups_for(role) for i in g.items}
    shown |= {i.key for i in menu.quick_add_for(role)} | {i.key for i in menu.bottom_bar_for(role)}
    assert not shown & {i.key for i in UNBUILT}
    assert "orders" in shown and "stock" in shown


@pytest.mark.django_db
def test_a_group_with_only_unbuilt_items_would_be_dropped(client, make_user):
    groups = {g.key: g for g in menu.groups_for("owner")}
    assert "reports" in groups  # it still has built reports (stock ledger, price changes, ...)
    assert all(i.built for g in groups.values() for i in g.items)


@pytest.mark.django_db
def test_an_unbuilt_page_still_answers_its_url(client, make_user):
    login(client, make_user, "owner")
    assert client.get("/portal/reports-profit/").status_code == 200  # the "coming soon" page


@pytest.mark.django_db
def test_staff_cannot_open_owner_only_page(client, make_user):
    login(client, make_user, "staff")
    assert client.get("/portal/offers/").status_code == 403
    assert client.get("/portal/orders/").status_code == 200


@pytest.mark.django_db
def test_coupons_are_for_staff_too_and_new_coupon_is_owner_only(client, make_user):
    items = {i.key: i for i in menu.all_items()}
    assert items["coupons"].roles == menu.ALL and items["new-coupon"].roles == menu.OWNER_ONLY
    login(client, make_user, "staff")
    assert client.get("/portal/coupons/").status_code == 200
    assert client.get("/portal/coupons/new/").status_code == 403


@pytest.mark.django_db
def test_unknown_portal_page_is_404(client, make_user):
    login(client, make_user, "owner")
    assert client.get("/portal/nope/").status_code == 404
    # items with their own route (Telegram) are not served by the generic empty page
    assert client.get("/portal/telegram/").status_code in (200, 404)


@pytest.mark.django_db
@pytest.mark.parametrize("item", SECTION_ITEMS, ids=lambda i: i.key)
def test_every_menu_url_renders_for_owner(client, make_user, item):
    login(client, make_user, "owner")
    response = client.get(item.url)
    assert response.status_code == 200
    assert item.plan in response.content.decode()


def test_menu_keys_are_unique():
    keys = [i.key for i in menu.all_items()]
    assert len(keys) == len(set(keys))


def test_telegram_item_points_to_literal_path():
    telegram = next(i for i in menu.all_items() if i.key == "telegram")
    assert telegram.url == "/portal/telegram/"


# T29 (the portal is English only, owner 2026-12-21)
@pytest.mark.django_db
@pytest.mark.parametrize("role", ["owner", "staff"])
def test_portal_is_english_for_staff_whose_stored_language_is_italian(client, make_user, role):
    user = login(client, make_user, role)
    assert user.language == "it"
    html = client.get("/portal/").content.decode()
    assert '<html lang="en" translate="no">' in html
    assert "Log out" in html and "Esci" not in html


@pytest.mark.django_db
def test_portal_language_switch_is_gone(client, make_user):
    with pytest.raises(NoReverseMatch):
        reverse("portal:set_language")
    user = login(client, make_user, "owner")
    # No view is registered: the portal catch-all answers 404 on GET and refuses a POST.
    assert client.get("/portal/language/").status_code == 404
    assert client.post("/portal/language/", {"language": "en"}).status_code in (404, 405)
    user.refresh_from_db()
    assert user.language == "it"
    html = client.get("/portal/").content.decode()
    assert 'class="p-lang"' not in html and "/portal/language/" not in html
    assert 'name="language"' not in html


@pytest.mark.django_db
def test_accounts_pages_stay_italian_for_an_italian_customer(client, make_user):
    customer = login(client, make_user, "customer")
    assert customer.language == "it"
    html = client.get("/accounts/password/change/").content.decode()
    assert '<html lang="it"' in html
    customer.language = "en"
    customer.save(update_fields=["language"])
    assert '<html lang="en"' in client.get("/accounts/password/change/").content.decode()


# T19 (portal part)
def assert_csp_and_no_inline_code(response, path):
    assert response.status_code == 200, path
    csp = response["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    html = response.content.decode()
    assert not INLINE_SCRIPT.search(html), path
    assert not STYLE_ATTR.search(html), path
    assert '"includeIndicatorStyles":false' in html
    assert '"allowEval":false' in html
    assert "hx-on" not in html
    assert "vendor/htmx.min.js" in html


def test_login_page_has_csp_htmx_config_and_no_inline_code(client):
    path = reverse("account_login")
    assert_csp_and_no_inline_code(client.get(path), path)


@pytest.mark.django_db
def test_portal_and_account_pages_have_csp_htmx_config_and_no_inline_code(client, make_user):
    make_user("owner@example.it", "owner")
    client.post(
        reverse("account_login"), {"login": "owner@example.it", "password": "pw-Str0ng!pass"}
    )
    # The 2FA setup page asks for a recent re-authentication.
    client.post(reverse("account_reauthenticate"), {"password": "pw-Str0ng!pass"})
    for path in [
        "/portal/",
        "/portal/orders/",
        reverse("account_change_password"),
        reverse("mfa_index"),
        reverse("mfa_activate_totp"),
        reverse("account_logout"),
        reverse("account_reauthenticate"),
    ]:
        assert_csp_and_no_inline_code(client.get(path), path)


@pytest.mark.django_db
def test_403_page_has_csp(client, make_user):
    login(client, make_user, "customer")
    assert "Content-Security-Policy" in client.get("/portal/")


def test_login_form_has_autocomplete_and_labels(client):
    html = client.get(reverse("account_login")).content.decode()
    assert 'autocomplete="username"' in html  # one box: email or username
    assert 'autocomplete="current-password"' in html
    assert "<label" in html


@pytest.mark.django_db
def test_login_error_shown_under_field(client, make_user):
    make_user("staff@example.it", "staff")
    response = client.post(
        reverse("account_login"), {"login": "staff@example.it", "password": "wrong"}
    )
    assert response.status_code == 200
    assert (
        'class="errorlist"' in response.content.decode()
        or 'class="err"' in response.content.decode()
    )


def test_portal_templates_have_no_inline_script_or_style():
    files = [
        *(BASE / "templates/portal").rglob("*.html"),
        *(BASE / "templates/allauth").rglob("*.html"),
    ]
    files += [*(BASE / "templates/account").rglob("*.html"), BASE / "templates/403.html"]
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert not INLINE_SCRIPT.search(text), f
        assert not STYLE_ATTR.search(text), f
        assert "hx-on" not in text, f


@pytest.mark.django_db
def test_portal_pages_opt_out_of_browser_auto_translate(client, make_user) -> None:
    """Chrome must not auto-translate the portal (IT → EN flash, rewritten product names)."""
    owner = make_user("translate@example.it", role="owner")
    owner.language = "en"
    owner.save(update_fields=["language"])
    client.force_login(owner)
    html = client.get("/portal/").content.decode()
    assert '<html lang="en" translate="no">' in html
    assert '<meta name="google" content="notranslate">' in html


def test_settings_items_have_literal_paths():
    items = {i.key: i for i in menu.all_items()}
    for key in ("settings-shop", "settings-shipping", "settings-payments", "users"):
        assert items[key].path == f"/portal/{key}/"
        assert menu.find_item(key) is None  # never served by the catch-all
