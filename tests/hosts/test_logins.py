"""Two logins that know nothing of each other."""

import re

import pytest
from django.contrib.auth.hashers import MD5PasswordHasher
from django.core import mail
from django.core.cache import cache
from django.test import Client

from apps.accounts import services
from apps.notify.rendering import render_email
from apps.notify.services import _to_staff, notify
from apps.orders import emails
from apps.portal.payments.views import pay_url

from .conftest import PORTAL, PW, SHOP

STAFF_LOGIN = "/accounts/login/"
SHOP_LOGIN = "/it/accedi/"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from apps.accounts import forms

    cache.clear()
    monkeypatch.setattr(forms, "RESET_MIN_SECONDS", 0)


def signed_in(client):
    return "_auth_user_id" in client.session


def _login(client, path, who, password=PW, **extra):
    return client.post(path, {"login": who, "password": password, **extra})


def test_staff_sign_in_on_the_portal_and_customers_on_the_shop(portal, shop, staff, customer):
    assert _login(portal, STAFF_LOGIN, staff.email)["Location"] == "/portal/"
    assert _login(shop, SHOP_LOGIN, customer.email).status_code == 302
    assert signed_in(portal) and signed_in(shop)


def _errors(response):
    return [str(e) for e in response.context["form"].non_field_errors()]


@pytest.mark.parametrize("field", ["email", "username"])
@pytest.mark.parametrize("side", ["staff on the shop", "customer on the portal"])
def test_the_right_password_on_the_wrong_site_is_a_wrong_password(
    portal, shop, staff, customer, side, field, monkeypatch
):
    user, client, path = (
        (staff, shop, SHOP_LOGIN) if side.startswith("staff") else (customer, portal, STAFF_LOGIN)
    )
    user.username = "somebody"
    user.save(update_fields=["username"])
    hashes = []
    real = MD5PasswordHasher.encode
    monkeypatch.setattr(
        MD5PasswordHasher, "encode", lambda self, *a, **k: hashes.append(1) or real(self, *a, **k)
    )
    right = _login(client, path, getattr(user, field))
    cost = len(hashes)
    hashes.clear()
    wrong = _login(client, path, getattr(user, field), "not-the-password")
    assert right.status_code == wrong.status_code == 200 and not signed_in(client)
    assert _errors(right) == _errors(wrong) != []
    assert cost == len(hashes) > 0  # no faster or slower answer gives the password away


def test_right_passwords_on_the_wrong_site_count_against_the_limit(shop, staff):
    for _ in range(5):
        _login(shop, SHOP_LOGIN, staff.email)
    assert "Too many" in _login(shop, "/en/login/", staff.email).text


def test_a_changed_port_does_not_start_a_new_count(staff):
    for port in range(1, 6):
        _login(Client(HTTP_HOST=f"{PORTAL}:{port}"), STAFF_LOGIN, staff.email, "wrong")
    last = _login(Client(HTTP_HOST=f"{PORTAL.upper()}:6"), STAFF_LOGIN, staff.email)
    assert "Too many" in last.text and not last.cookies.get("sessionid")


def test_a_copied_session_cookie_is_ended(portal, shop, staff, customer):
    for user, home, host, path in (
        (staff, portal, SHOP, "/it/"),
        (customer, shop, PORTAL, STAFF_LOGIN),
    ):
        home.force_login(user)
        thief = Client(HTTP_HOST=host)
        thief.cookies["sessionid"] = home.cookies["sessionid"].value
        r = thief.get(path)
        assert r.status_code == 200 and not r.context["user"].is_authenticated
        assert not signed_in(home)  # the session itself is gone


def test_logout_stays_on_its_own_site(portal, shop, owner, customer):
    portal.force_login(owner)
    shop.force_login(customer)
    out = portal.post("/accounts/logout/")
    assert out["Location"] == STAFF_LOGIN
    page = portal.get(out["Location"])
    assert page.status_code == 200 and 'name="password"' in page.text
    assert signed_in(shop)  # the customer's login is another one
    assert portal.get("/accounts/logout/")["Location"] == STAFF_LOGIN  # already logged out
    assert shop.post("/accounts/logout/")["Location"] == "/"


def test_next_never_leaves_the_site(portal, shop, staff, customer):
    r = _login(portal, STAFF_LOGIN, staff.email, next=f"http://{SHOP}/it/")
    assert r["Location"] == "/portal/"
    r = _login(shop, SHOP_LOGIN, customer.email, next=f"http://{PORTAL}/portal/")
    assert PORTAL not in r["Location"]


def test_cookies_belong_to_one_host(portal, shop, staff, customer):
    _login(portal, STAFF_LOGIN, staff.email)
    _login(shop, SHOP_LOGIN, customer.email)
    for client in (portal, shop):
        assert client.cookies and not any(c["domain"] for c in client.cookies.values())


def test_a_form_of_the_other_site_is_refused(staff, customer):
    for host, origin, user, path in (
        (PORTAL, SHOP, staff, "/accounts/logout/"),
        (SHOP, PORTAL, customer, "/accounts/logout/"),
    ):
        client = Client(HTTP_HOST=host, enforce_csrf_checks=True)
        client.force_login(user)
        client.cookies["csrftoken"] = token = "a" * 32
        data = {"csrfmiddlewaretoken": token}
        assert client.post(path, data, HTTP_ORIGIN=f"http://{origin}").status_code == 403
        assert client.post(path, data, HTTP_ORIGIN=f"http://{host}").status_code == 302


def test_password_reset_serves_only_its_own_accounts(portal, shop, staff, customer):
    reset = "/accounts/password/reset/"
    other = shop.post(reset, {"email": staff.email})
    assert not mail.outbox
    own = shop.post(reset, {"email": customer.email})
    assert (other.status_code, other["Location"]) == (own.status_code, own["Location"])
    assert [f"http://{SHOP}/accounts/password/reset/key/" in m.body for m in mail.outbox] == [True]
    portal.post(reset, {"email": customer.email})
    assert len(mail.outbox) == 1
    # asking on the shop a moment ago did not use up the portal's one request a minute
    portal.post(reset, {"email": staff.email}, HTTP_HOST=f"{PORTAL}:31337")
    assert f"http://{PORTAL}/accounts/password/reset/key/" in mail.outbox[1].body


def test_an_invite_link_works_on_the_portal_only(portal, shop, owner):
    services.add_staff(actor=owner, email="new@example.test", full_name="N", language="en")
    path = re.search(rf"http://{re.escape(PORTAL)}(/accounts/\S+)", mail.outbox[0].body).group(1)
    wrong = shop.get(path, follow=True)
    assert 'name="password1"' not in wrong.text
    right = portal.get(path, follow=True)
    assert 'name="password1"' in right.text
    done = portal.post(
        right.request["PATH_INFO"],
        {"password1": "Zx-new-Pass-7421", "password2": "Zx-new-Pass-7421"},
        follow=True,
    )
    assert 'href="/accounts/login/"' in done.text and "/it/accedi/" not in done.text
    assert _login(portal, STAFF_LOGIN, "new@example.test", "Zx-new-Pass-7421").status_code == 302


def test_staff_mails_name_the_portal_and_customer_mails_the_shop(owner, customer, settings):
    settings.MAIL_CLIENT = "integrations.mail.fake.FakeMailClient"
    settings.OWNER_ALERT_EMAIL = "alerts@example.test"
    services.add_staff(actor=owner, email="new@example.test", full_name="N", language="en")
    assert f"http://{SHOP}" not in mail.outbox[0].body and f"http://{PORTAL}" in mail.outbox[0].body

    def sent(**to):
        row = notify(template="generic", context={"title": "T", "message": "M", "url": ""}, **to)
        out = render_email(row.template, row.context, row.language, staff=_to_staff(row))
        return out.text + out.html

    for to in ({"user": owner}, {}):
        assert f"http://{PORTAL}" in sent(**to) and f"http://{SHOP}" not in sent(**to)
    for to in ({"user": customer}, {"to_address": "guest@example.test"}):
        assert f"http://{SHOP}" in sent(**to) and PORTAL not in sent(**to)


class _Order:
    number = "NR-2026-000001"
    language = "it"


def test_links_in_mails_and_qr_codes(rf):
    assert emails.portal_order_url(_Order()).startswith(f"http://{PORTAL}/portal/orders/")
    assert emails.portal_return_url("R1").startswith(f"http://{PORTAL}/portal/returns/")
    assert emails.account_url("it").startswith(f"http://{SHOP}/it/")
    link = pay_url(rf.get("/portal/", HTTP_HOST=PORTAL), _Order(), "tok")
    assert link.startswith(f"http://{SHOP}/it/") and link.endswith("?p=tok")
