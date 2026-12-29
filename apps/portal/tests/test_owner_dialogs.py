"""The owner's money panel, owner actions and sorry coupon in the order page's dialog: the password
comes first in the dialog too, a POST that finds it too old writes nothing and is never replayed."""

# ruff: noqa: F403, F405

import re

import pytest
from django.urls import reverse

from apps.marketing.models import Coupon
from apps.orders.models import Order, OrderCredit, Payment

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
HX = {"HTTP_HX_REQUEST": "true"}
PASSWORD = "Owner-Dialog-Pass-91"


@pytest.fixture
def order(make_confirmed) -> Order:
    return make_confirmed("pickup")


@pytest.fixture
def boss(owner, owner_client):
    owner.set_password(PASSWORD)
    owner.save()
    owner_client.force_login(owner)
    stale(owner_client)
    return owner_client


def urls(order) -> dict[str, str]:
    n = {"number": order.number}
    return {
        "money": reverse("portal:payments_order", kwargs=n),
        "pin": reverse("portal:order_owner_action", kwargs={**n, "action": "reset-pin"}),
        "sorry": reverse("portal:coupon_sorry", kwargs=n),
    }


def hidden(html: str, near: str = "") -> dict[str, str]:
    forms = [f for f in re.findall(r"<form\b.*?</form>", html, re.S) if near in f]
    return dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', forms[0]))


@pytest.mark.parametrize("key", ["money", "pin", "sorry"])
def test_the_password_comes_first_in_the_dialog(boss, order, key):
    url = urls(order)[key] + "?modal=1"
    step = boss.get(url, **HX)
    html = step.content.decode()
    assert step.status_code == 200 and "<html" not in html and 'type="password"' in html
    assert "no-store" in step["Cache-Control"] and 'name="form_key"' not in html
    wrong = boss.post(url, {"password_step": "1", "password": "nope"}, **HX)
    assert wrong.status_code == 422 and "has-error" in wrong.content.decode()
    assert "nope" not in wrong.content.decode()
    assert 'type="password"' in boss.get(url, **HX).content.decode()  # the gate is still closed
    right = boss.post(url, {"password_step": "1", "password": PASSWORD}, **HX)
    assert right.status_code == 303 and right["Location"] == url
    form = boss.get(url, **HX).content.decode()
    assert 'type="password"' not in form and "<html" not in form and 'hx-post="' in form
    # sent twice: the second one only gets the form
    assert boss.post(url, {"password_step": "1", "password": PASSWORD}, **HX).status_code == 303


@pytest.mark.parametrize("key", ["money", "pin", "sorry"])
def test_others_never_see_the_password_and_full_pages_keep_allauth(
    client, staff_client, boss, order, key
):
    url = urls(order)[key]
    assert staff_client.get(url + "?modal=1", **HX).status_code == 403
    data = {"password_step": "1", "password": PASSWORD}
    assert staff_client.post(url + "?modal=1", data, **HX).status_code == 403
    assert client.get(url + "?modal=1", **HX).status_code == 302
    for full in (boss.get(url), boss.get(url + "?modal=1")):
        assert full.status_code == 302 and "/accounts/reauthenticate/" in full["Location"]
    # the password form sent without htmx: the password must not be stored in the session
    plain = boss.post(url + "?modal=1", data)
    assert plain.status_code == 303 and plain["Location"] == url
    assert PASSWORD not in str(dict(boss.session.items()))


def test_wrong_passwords_are_limited(boss, order, settings):
    settings.ACCOUNT_RATE_LIMITS = {**settings.ACCOUNT_RATE_LIMITS, "reauthenticate": "2/m/user"}
    url = urls(order)["pin"] + "?modal=1"
    bad = {"password_step": "1", "password": "nope"}
    codes = [boss.post(url, bad, **HX).status_code for _ in range(3)]
    assert codes == [422, 422, 429]
    right = boss.post(url, {"password_step": "1", "password": PASSWORD}, **HX)
    assert right.status_code == 429


def test_a_post_after_the_password_ran_out_is_dropped_not_replayed(boss, order):
    url = urls(order)["money"] + "?modal=1"
    reauth(boss)
    data = hidden(boss.get(url, **HX).content.decode(), 'value="credit"')
    stale(boss)
    late = boss.post(url, {**data, "amount": "1.00", "reason": "late"}, **HX)
    assert "Nothing was saved" in late.content.decode()
    assert "account_reauthentication_state" not in boss.session
    done = boss.post(url, {"password_step": "1", "password": PASSWORD}, **HX)
    assert done.status_code == 303
    assert not OrderCredit.objects.filter(order=order).exists()


def test_money_panel_answers_in_the_dialog_once(boss, order):
    url = urls(order)["money"] + "?modal=1"
    reauth(boss)
    first = boss.get(url, **HX).content.decode()
    assert "data-pe-refresh" not in first
    data = {**hidden(first, 'value="credit"'), "amount": "1.00", "reason": "scratch"}
    saved = boss.post(url, data, **HX)
    assert saved.status_code == 303 and saved["Location"].endswith("?modal=1&done=1")
    html = boss.get(saved["Location"], **HX).content.decode()
    assert "The credit was recorded." in html and "data-pe-refresh" in html
    boss.post(url, data, **HX)  # the same form again
    assert OrderCredit.objects.filter(order=order).count() == 1


def test_owner_action_in_the_dialog(boss, order):
    url = urls(order)["pin"] + "?modal=1"
    reauth(boss)
    data = hidden(boss.get(url, **HX).content.decode())
    bad = boss.post(url, {**data, "reason": ""}, **HX)
    assert bad.status_code == 422 and "<html" not in bad.content.decode()
    data = hidden(bad.content.decode())
    good = boss.post(url, {**data, "reason": "lost it"}, **HX)
    assert good.status_code == 204 and order.number in good["HX-Location"]
    assert Order.objects.get(pk=order.pk).pin_version == order.pin_version + 1


def test_sorry_coupon_in_the_dialog(boss, order):
    url = urls(order)["sorry"] + "?modal=1"
    reauth(boss)
    data = {**hidden(boss.get(url, **HX).content.decode()), "kind": "amount", "valid_days": "30"}
    bad = boss.post(url, {**data, "value": ""}, **HX)
    assert bad.status_code == 422 and "<html" not in bad.content.decode()
    before = Coupon.objects.count()
    good = boss.post(url, {**data, "value": "5"}, **HX)
    assert good.status_code == 204 and Coupon.objects.count() == before + 1


def test_ending_a_paid_order_opens_the_owner_dialog(owner_client, staff_client, order):
    detail = reverse("portal:order_detail", kwargs={"number": order.number})
    cancel = reverse(
        "portal:order_owner_action", kwargs={"number": order.number, "action": "cancel"}
    )
    assert cancel not in owner_client.get(detail).content.decode()  # nothing paid: the small form
    Payment.objects.create(order=order, kind="payment", method="cash", amount=10)
    html = owner_client.get(detail).content.decode()
    assert f'hx-get="{cancel}?modal=1"' in html and 'name="action" value="cancel"' not in html
    assert cancel not in staff_client.get(detail).content.decode()
