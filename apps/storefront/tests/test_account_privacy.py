# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-007 S1: GDPR export and delete pages (T70, T71).

The views are tested against a fake of `apps.accounts.privacy_services` (the P1 contract), so these
tests do not depend on P1's internals. The tests at the end run the real P1 services."""

import json
import sys
from types import SimpleNamespace

import pytest

from apps.accounts.models import User
from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.orders.tests.svc import make_customer, place, stock_up
from apps.storefront.tests.account_helpers import _account_env, fresh, u

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


class FakeService:
    def __init__(self):
        self.blockers: list[str] = []
        self.calls: list[str] = []

    def erasure_blockers(self, user):
        return list(self.blockers)

    def export_personal_data(self, user):
        self.calls.append("export")
        return {"format": "nrgiftshop-personal-data/1", "user": {"id": user.pk}, "note": "caffè"}

    def erase_customer(self, user):
        self.calls.append("erase")
        if self.blockers:
            return SimpleNamespace(done=False, blockers=tuple(self.blockers), counts={})
        User.objects.filter(pk=user.pk).update(is_active=False)
        return SimpleNamespace(done=True, blockers=(), counts={"orders": 0})


@pytest.fixture
def svc(monkeypatch):
    import apps.accounts

    fake = FakeService()
    monkeypatch.setitem(sys.modules, "apps.accounts.privacy_services", fake)
    monkeypatch.setattr(apps.accounts, "privacy_services", fake, raising=False)
    return fake


@pytest.fixture
def me(client):
    user = make_customer()
    client.force_login(user)
    fresh(client, user)
    return user


# --- export ------------------------------------------------------------------------------------
def test_export_page_and_download(client, me, svc):
    page = client.get(u("account_export"))
    assert page.status_code == 200 and "Download my data" in page.text
    assert page["Cache-Control"] == "no-store"
    r = client.post(u("account_export"))
    assert r.status_code == 200
    assert r["Content-Type"].startswith("application/json")
    assert r["Content-Disposition"].startswith('attachment; filename="nrgiftshop-data-')
    assert r["Content-Disposition"].endswith('.json"')
    assert r["Cache-Control"] == "no-store"
    body = json.loads(r.content)
    assert body["user"]["id"] == me.pk and body["note"] == "caffè"


def test_export_needs_fresh_auth(client, svc):
    client.force_login(make_customer())  # no fresh stamp
    r = client.post(u("account_export"))
    assert r.status_code == 302 and u("account_confirm") in r["Location"]
    assert svc.calls == []


def test_export_expired_stamp_is_stale(client, me, svc):
    session = client.session
    session["nr_auth"] = {"uid": me.pk, "at": 1}
    session.save()
    assert client.post(u("account_export")).status_code == 302


def test_export_stamp_of_another_user_is_stale(client, svc):
    client.force_login(make_customer())
    fresh(client, make_customer())
    assert client.get(u("account_export")).status_code == 302


def test_export_is_limited_to_three_a_day(client, me, svc):
    codes = [client.post(u("account_export")).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert svc.calls == ["export"] * 3


def test_export_requires_a_customer(client, owner, svc):
    client.force_login(owner)
    assert client.get(u("account_export")).status_code == 302
    assert svc.calls == []


# --- delete ------------------------------------------------------------------------------------
def test_delete_ready_form(client, me, svc):
    r = client.get(u("account_delete"))
    assert r.status_code == 200
    assert "I understand that this cannot be undone" in r.text and "What we must keep" in r.text


def test_delete_lists_blockers_on_get(client, me, svc):
    svc.blockers = ["open_order", "money_due"]
    r = client.get(u("account_delete"))
    assert r.status_code == 200
    assert "You have an order that is not finished yet." in r.text
    assert "Pay the balance from the order page, then try again." in r.text
    assert "I understand" not in r.text


def test_delete_without_the_checkbox_is_422(client, me, svc):
    r = client.post(u("account_delete"), {})
    assert r.status_code == 422 and "Please tick the box" in r.text
    assert svc.calls == []


def test_delete_with_blockers_is_a_409_page(client, me, svc):
    svc.blockers = ["return_window", "paypal_claim_window"]
    r = client.post(u("account_delete"), {"understand": "on"})
    assert r.status_code == 409
    assert "delivered recently" in r.text and "PayPal payment is still within the dispute" in r.text
    me.refresh_from_db()
    assert me.is_active


@pytest.mark.parametrize(
    "code",
    [
        "open_order",
        "under_review",
        "return_window",
        "payment_in_flight",
        "money_held",
        "money_due",
        "paypal_claim_window",
        "payment_unresolved",
        "refund_in_flight",
        "webhook_pending",
        "label_open",
        "open_return",
    ],
)
def test_every_blocker_code_has_its_own_wording(client, me, svc, code):
    from apps.storefront.views.account_privacy import BLOCKER_TEXT, FALLBACK_TEXT

    assert code in BLOCKER_TEXT and BLOCKER_TEXT[code] != FALLBACK_TEXT
    svc.blockers = [code]
    html = client.get(u("account_delete")).text
    assert (
        str(BLOCKER_TEXT[code][0]).replace("'", "&#x27;") in html
        or str(BLOCKER_TEXT[code][0]) in html
    )


def test_unknown_blocker_code_gets_the_generic_line(client, me, svc):
    svc.blockers = ["something_new"]
    assert "Something on your account is still open." in client.get(u("account_delete")).text


def test_delete_success_logs_out_and_goes_home(client, me, svc):
    r = client.post(u("account_delete"), {"understand": "on"})
    assert r.status_code == 303 and r["Location"] == u("home")
    assert svc.calls == ["erase"]
    assert client.get(u("account")).status_code == 302  # logged out
    # the message waits in the cookie store (the home page shows it once the shell renders messages)
    assert client.cookies["messages"].value


def test_delete_needs_fresh_auth_and_is_rate_limited(client, svc):
    client.force_login(make_customer())
    assert client.post(u("account_delete"), {"understand": "on"}).status_code == 302
    user = make_customer()
    client.force_login(user)
    fresh(client, user)
    svc.blockers = ["open_order"]
    codes = [client.post(u("account_delete"), {"understand": "on"}).status_code for _ in range(6)]
    assert codes == [409] * 5 + [429]


# --- the real P1 services (no fake) ------------------------------------------------------------
@pytest.fixture
def stocked(owner, make_product):
    item = make_product("Rosa").variants.get()
    stock_up(owner, item, 50)
    return item


def test_real_service_exports_for_a_customer(client):
    user = make_customer()
    client.force_login(user)
    fresh(client, user)
    r = client.post(u("account_export"))
    assert r.status_code == 200
    body = json.loads(r.content)
    assert body["format"] == "nrgiftshop-personal-data/1"
    assert r["Content-Disposition"].startswith('attachment; filename="nrgiftshop-data-')


def test_real_export_is_limited_to_three_a_day(client):
    user = make_customer()
    client.force_login(user)
    fresh(client, user)
    codes = [client.post(u("account_export")).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_real_delete_with_an_open_order_is_refused(client, stocked):
    user = make_customer()
    place((stocked, 1), user=user)
    client.force_login(user)
    fresh(client, user)
    page = client.get(u("account_delete"))
    assert page.status_code == 200 and "You have an order that is not finished yet." in page.text
    r = client.post(u("account_delete"), {"understand": "on"})
    assert r.status_code == 409
    assert "You have an order that is not finished yet." in r.text
    user.refresh_from_db()
    assert user.is_active and user.erased_at is None
    assert client.get(u("account")).status_code == 200  # still logged in


def test_real_delete_without_orders_erases_logs_out_and_says_so_once(client):
    user = make_customer()
    client.force_login(user)
    fresh(client, user)
    r = client.post(u("account_delete"), {"understand": "on"})
    assert r.status_code == 303 and r["Location"] == u("home")
    user.refresh_from_db()
    assert not user.is_active and user.erased_at is not None
    home = client.get(r["Location"])
    assert home.status_code == 200
    html = home.content.decode()
    assert html.count("Your account has been deleted. Thank you for shopping with us.") == 1
    assert 'class="flash-msgs"' in html
    again = client.get(u("home")).content.decode()
    assert "Your account has been deleted" not in again
    assert client.get(u("account")).status_code == 302  # logged out


@pytest.mark.parametrize("name", ["NotCustomerError", "AlreadyErasedError"])
def test_privacy_errors_keep_their_status(client, monkeypatch, name):
    from apps.accounts import privacy_services

    error = getattr(privacy_services, name)
    expected = {"NotCustomerError": 403, "AlreadyErasedError": 409}[name]
    assert error.status == expected

    def boom(user):
        raise error("x")

    monkeypatch.setattr(privacy_services, "export_personal_data", boom)
    monkeypatch.setattr(privacy_services, "erase_customer", boom)
    monkeypatch.setattr(privacy_services, "erasure_blockers", boom)
    user = make_customer()
    client.force_login(user)
    fresh(client, user)
    assert client.post(u("account_export")).status_code == expected
    assert client.get(u("account_delete")).status_code == expected
    assert client.post(u("account_delete"), {"understand": "on"}).status_code == expected
