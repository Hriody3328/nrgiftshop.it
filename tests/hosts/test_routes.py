"""Which site answers what, and that neither leads to the other."""

import re

import pytest
from django.conf import settings
from django.test import Client, override_settings
from django.urls import get_resolver

from apps.core import host_paths
from apps.core.hosts import Face, face_of, portal_url, shop_url
from apps.core.views.errors import server_error

ADMIN = f"/{settings.ADMIN_URL}"
SHOP_LINK = re.compile(r'(?:href|action)="(?:/|/(?:it|en)/[^"]*|https?://shop\.test[^"]*)"')


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("shop.test", Face.SHOP),
        ("SHOP.test:8000", Face.SHOP),
        ("shop.test.", Face.SHOP),
        ("portal.shop.test", Face.PORTAL),
        ("portal.shop.test:443", Face.PORTAL),
        ("other.test", Face.NONE),
        ("evilportal.shop.test", Face.NONE),
        ("127.0.0.1", Face.NONE),
    ],
)
def test_the_host_names_the_site(host, expected):
    assert face_of(host) is expected


def test_one_address_is_single_mode(settings):
    settings.PORTAL_URL = ""
    assert face_of("anything") is Face.SINGLE
    assert portal_url("/portal/x/") == "http://shop.test/portal/x/"


def test_absolute_addresses():
    assert shop_url("/it/") == "http://shop.test/it/"
    assert portal_url("/portal/orders/") == "http://portal.shop.test/portal/orders/"


# What each top-level URL group is for. A new group fails the test below until it is placed here
# (and, for the portal, in `host_paths`).
SHOP_ONLY = (
    "robots.txt",
    "",  # the storefront's root files; /favicon.ico also answers on the portal
    "i18n/",
    "accounts/signup/",
    "accounts/email/",
    "accounts/3rdparty/",
    "accounts/3rdparty/signup/",
    "accounts/social/signup/",
    "accounts/social/connections/",
    "accounts/google/login/token/",
    "accounts/google/",
    "payments/",
    "fulfilment/",
    "it/",
    "en/",
)
BOTH = ("accounts/", "accounts/password/reset/")
PORTAL_ONLY = ("portal/telegram/", "portal/media/<path:path>", "portal/", settings.ADMIN_URL)


def test_every_url_group_is_classified():
    groups = {str(p.pattern) for p in get_resolver().url_patterns}
    assert groups <= {*SHOP_ONLY, *BOTH, *PORTAL_ONLY}, "say in host_paths.py who serves it"
    for group in (g for g in SHOP_ONLY if g):
        assert not host_paths.served(Face.PORTAL, f"/{group}"), group
    for group in PORTAL_ONLY:
        assert not host_paths.served(Face.SHOP, f"/{group}"), group


PORTAL_CLOSED = [
    "/it/",
    "/en/shop/",
    "/it/accedi/",
    "/payments/paypal/webhook/",
    "/fulfilment/sendcloud/webhook/",
    "/i18n/setlang/",
    "/accounts/google/login/",
    "/accounts/signup/",
    "/accounts/3rdparty/",
    "/sitemap.xml",
    "/robots.txt",
    "/nothing",
    "/PORTAL/",
]


@pytest.mark.parametrize("path", PORTAL_CLOSED)
@pytest.mark.parametrize("method", ["get", "post"])
def test_the_portal_address_has_no_shop(portal, path, method):
    r = getattr(portal, method)(path)
    assert r.status_code == 404
    assert r["X-Robots-Tag"] == "noindex, nofollow"
    assert "Back to the portal" in r.text and not SHOP_LINK.search(r.text)


@pytest.mark.parametrize(
    "path",
    [
        "/portal",
        "/portal/",
        "/portal/orders/",
        "/portal/telegram/",
        "/accounts/2fa",
        "/accounts/2fa/",
        ADMIN,
        ADMIN.rstrip("/"),
    ],
)
@pytest.mark.parametrize("method", ["get", "post"])
def test_the_shop_address_has_no_portal(shop, path, method):
    r = getattr(shop, method)(path)
    assert r.status_code == 404 and "Location" not in r and "X-Robots-Tag" not in r
    # (the language switch repeats the address the visitor typed; nothing else names the portal)
    assert "portal" not in r.text.replace(f'value="{path}"', "").lower()


def test_even_a_signed_in_owner_gets_no_portal_on_the_shop(shop, owner):
    shop.force_login(owner)
    assert shop.get("/portal/").status_code == 404
    assert "_auth_user_id" not in shop.session


def test_the_portal_address_opens_the_login_then_home(portal, owner):
    first = portal.get("/")
    assert first.status_code == 302 and first["Location"] == "/portal/"
    login = portal.get("/", follow=True)
    assert login.redirect_chain[-1][0].startswith("/accounts/login/")
    assert 'name="password"' in login.text and not SHOP_LINK.search(login.text)
    portal.force_login(owner)
    home = portal.get("/", follow=True)
    assert home.status_code == 200 and home["X-Robots-Tag"] == "noindex, nofollow"


def test_a_missing_last_slash_is_added_on_the_portal(portal):
    r = portal.get("/accounts/login")
    assert r.status_code == 301 and r["Location"] == "/accounts/login/"
    assert portal.get("/portal")["Location"] == "/portal/"


def test_an_old_form_on_the_portal_gets_a_portal_page():
    strict = Client(HTTP_HOST="portal.shop.test", enforce_csrf_checks=True)
    r = strict.post("/accounts/login/", {"login": "x", "password": "y"})
    assert r.status_code == 403 and "This page is too old" in r.text
    assert 'href="/portal/"' in r.text and not SHOP_LINK.search(r.text)


def test_server_error_pages(rf):
    page = server_error(rf.get("/portal/", HTTP_HOST="portal.shop.test"))
    assert page.status_code == 500 and 'href="/portal/"' in page.text
    assert "/portal/" not in server_error(rf.get("/it/", HTTP_HOST="shop.test")).text


def test_the_staff_login_address_on_the_shop_is_the_shop_login(shop):
    r = shop.get("/accounts/login/?next=/it/account/")
    assert r.status_code == 302 and r["Location"] == "/it/accedi/?next=/it/account/"
    assert shop.post("/accounts/login/", {"login": "x", "password": "y"}).status_code == 404


def test_the_shop_works_and_never_names_the_portal(shop):
    for path in ("/it/", "/en/", "/it/accedi/", "/accounts/password/reset/", "/robots.txt"):
        r = shop.get(path)
        assert r.status_code == 200, path
        assert "/portal" not in r.text and "portal.shop.test" not in r.text, path


@pytest.mark.django_db(transaction=True)  # the webhooks' rate limiter wants no open transaction
def test_webhooks_answer_on_the_shop_without_a_redirect(shop):
    for path in ("/payments/paypal/webhook/", "/fulfilment/sendcloud/webhook/"):
        r = shop.post(path, b"{}", content_type="application/json")
        assert r.status_code not in (301, 302, 404), path


def test_another_allowed_host_serves_only_the_health_check():
    other = Client(HTTP_HOST="other.test")
    for path in ("/", "/it/", "/portal/", "/accounts/login/", "/robots.txt"):
        assert other.get(path).status_code == 404
    assert other.get("/healthz/live").status_code == 200
    assert Client(HTTP_HOST="evil.test").get("/it/").status_code == 400


@override_settings(DEBUG=True)
def test_a_developers_ip_address_shows_the_shop():
    assert face_of("127.0.0.1:8000") is Face.SHOP


MENU = ["/portal/", "/portal/orders/", "/portal/products/", "/portal/pages/", "/portal/banners/"]


@pytest.mark.parametrize(
    "path", [*MENU, ADMIN, "/accounts/logout/", "/accounts/2fa/", "/portal/nope/"]
)
def test_portal_pages_have_no_link_to_the_shop(portal, owner, path):
    portal.force_login(owner)
    r = portal.get(path)
    assert not SHOP_LINK.search(r.text), SHOP_LINK.search(r.text)


def test_old_shared_address_logout_and_errors_stay_in_the_portal(settings, client, owner):
    """One shared address (the preview): no split, but the portal still never leads to the shop."""
    settings.PORTAL_URL = ""
    settings.ALLOWED_HOSTS = ["testserver"]
    client.force_login(owner)
    lost = client.get("/portal/nope/nope/")
    assert lost.status_code == 404 and not SHOP_LINK.search(lost.text)
    assert client.post("/accounts/logout/")["Location"] == "/accounts/login/"
