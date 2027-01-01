# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-007 S1: account home, profile, addresses (T62, T63, T64, T73)."""

import pytest

from apps.accounts.models import Address, CustomerProfile, User
from apps.accounts.services import grant_verified
from apps.orders.tests.conftest import owner, shop_ready
from apps.orders.tests.svc import make_customer
from apps.storefront.tests.account_helpers import (
    INLINE_SCRIPT,
    STYLE_ATTR,
    _account_env,
    add_address,
    phone_of,
    u,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]

PAGES = [
    ("account", ()),
    ("account_profile", ()),
    ("account_addresses", ()),
    ("account_address_new", ()),
    ("account_orders", ()),
    ("account_settings", ()),
    ("account_confirm", ()),
]


# --- T62 ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "args"), PAGES)
def test_anonymous_goes_to_login_with_next(client, name, args):
    r = client.get(u(name, *args))
    assert r.status_code == 302
    assert r["Location"].startswith(u("login") + "?next=")
    assert r["Cache-Control"] == "no-store"


@pytest.mark.parametrize(("name", "args"), PAGES)
def test_staff_goes_to_the_login_page_never_to_the_portal(client, owner, name, args):
    client.force_login(owner)
    r = client.get(u(name, *args))
    assert r.status_code == 302 and r["Location"] == u("login")


@pytest.mark.parametrize(("name", "args"), PAGES)
def test_account_pages_are_hardened_and_clean(client, name, args):
    client.force_login(make_customer())
    r = client.get(u(name, *args))
    assert r.status_code == 200
    assert r["Cache-Control"] == "no-store" and r["X-Robots-Tag"] == "noindex"
    assert r["Referrer-Policy"] == "same-origin"
    assert not INLINE_SCRIPT.search(r.text) and not STYLE_ATTR.search(r.text)


@pytest.mark.parametrize("lang", ["it", "en"])
@pytest.mark.parametrize(("name", "args"), PAGES)
def test_render_smoke_both_languages(client, name, args, lang):
    client.force_login(make_customer())
    assert client.get(u(name, *args, lang=lang)).status_code == 200


def test_home_shows_the_level_card_and_the_prompt(client):
    user = make_customer(registered=False)
    client.force_login(user)
    html = client.get(u("account")).text
    assert "Complete your profile" in html and "your mobile number" in html
    assert "a delivery address" in html and "your name" in html
    assert "No orders yet." in html


def test_level_card_after_verified_was_revoked_points_to_the_contact_page(client):
    from apps.audit.services import log_activity

    user = make_customer()
    client.force_login(user)
    plain = client.get(u("account")).text
    assert "Pay on delivery is not available" not in plain
    assert "After your first paid delivery" in plain
    log_activity("customer.verified_revoked", obj=user, data={"reason": "refused"})
    html = client.get(u("account")).text
    assert "Pay on delivery is not available for your account. Please contact us." in html
    assert f'href="{u("contact")}"' in html and "After your first paid delivery" not in html
    it = client.get(u("account", lang="it")).text
    assert "Il pagamento alla consegna non è disponibile per il tuo account." in it


def test_home_for_a_registered_and_a_verified_customer(client):
    user = make_customer()
    client.force_login(user)
    html = client.get(u("account")).text
    assert "Registered customer" in html and "Complete your profile" not in html
    verified = make_customer(verified=True)
    client.force_login(verified)
    html = client.get(u("account", lang="it")).text
    assert (
        "Sei un cliente verificato ✔ — ora puoi ordinare senza anticipo e pagare alla consegna"
        in html
    )


def test_home_welcome_note(client):
    client.force_login(make_customer())
    assert "Your account is ready" in client.get(u("account") + "?welcome=1").text


# --- T63 ---------------------------------------------------------------------------------------
def _profile_post(**kw):
    data = {
        "full_name": "Anna Bianchi",
        "phone": "333 123 4567",
        "addr-recipient_name": "Anna Bianchi",
        "addr-street": "Via dei Neri 5",
        "addr-cap": "50122",
        "addr-city": "Firenze",
        "addr-province": "fi",
    }
    data.update(kw)
    return data


def test_profile_422_keeps_the_values(client):
    user = make_customer(registered=False)
    client.force_login(user)
    r = client.post(u("account_profile"), _profile_post(phone="12", **{"addr-cap": "5x"}))
    assert r.status_code == 422
    assert "Enter a valid mobile number." in r.text and "Enter a 5-digit CAP." in r.text
    assert 'value="Anna Bianchi"' in r.text and 'value="Via dei Neri 5"' in r.text
    assert not Address.objects.filter(user=user).exists()


def test_profile_success_clears_the_prompt(client):
    user = make_customer(registered=False)
    client.force_login(user)
    r = client.post(u("account_profile"), _profile_post())
    assert r.status_code == 303 and r["Location"] == u("account")
    page = client.get(r["Location"]).text
    assert "Your profile has been saved." in page
    assert "Complete your profile" not in page and "Registered customer" in page
    user.refresh_from_db()
    assert user.full_name == "Anna Bianchi" and phone_of(user) == "+393331234567"
    address = Address.objects.get(user=user)
    assert address.province == "FI" and address.is_default


def test_profile_for_a_customer_with_an_address_has_no_address_fieldset(client):
    client.force_login(make_customer())
    html = client.get(u("account_profile")).text
    assert "addr-street" not in html and "Manage my addresses" in html
    assert "readonly" in html  # the email


def test_profile_email_is_read_only_and_cannot_be_posted(client):
    user = make_customer()
    client.force_login(user)
    before = user.email
    client.post(
        u("account_profile"), {"full_name": "New Name", "phone": "3331112233", "email": "x@y.it"}
    )
    user.refresh_from_db()
    assert user.email == before and user.full_name == "New Name"


def test_profile_rate_limit(client):
    client.force_login(make_customer())
    codes = [
        client.post(u("account_profile"), {"full_name": "A B", "phone": "3331112233"}).status_code
        for _ in range(31)
    ]
    assert codes[-1] == 429 and set(codes[:30]) == {303}


# --- T64 ---------------------------------------------------------------------------------------
def test_address_list_and_actions(client):
    user = make_customer()
    second = add_address(user, street="Via Verdi 2", label="Work")
    client.force_login(user)
    html = client.get(u("account_addresses")).text
    assert "Default" in html and "Make default" in html and "Delete" in html
    assert u("account_address_default", str(second.pk)) in html
    r = client.post(u("account_address_default", str(second.pk)))
    assert r.status_code == 303
    second.refresh_from_db()
    assert second.is_default


def test_add_edit_delete_an_address(client):
    user = make_customer()
    client.force_login(user)
    data = {
        "recipient_name": "Luca",
        "street": "Via Nuova 3",
        "cap": "50100",
        "city": "Firenze",
        "province": "FI",
    }
    r = client.post(u("account_address_new"), data)
    assert r.status_code == 303
    new = Address.objects.get(user=user, recipient_name="Luca")
    assert not new.is_default
    r = client.post(
        u("account_address_edit", str(new.pk)),
        {**data, "street": "Via Nuova 4", "make_default": "on"},
    )
    assert r.status_code == 303
    new.refresh_from_db()
    assert new.street == "Via Nuova 4" and new.is_default
    assert client.post(u("account_address_delete", str(new.pk))).status_code == 303
    assert not Address.objects.filter(pk=new.pk).exists()


def test_address_422_keeps_values(client):
    client.force_login(make_customer())
    r = client.post(
        u("account_address_new"),
        {
            "recipient_name": "Luca",
            "street": "Via Nuova 3",
            "cap": "abc",
            "city": "Roma",
            "province": "RM",
        },
    )
    assert r.status_code == 422 and "Enter a 5-digit CAP." in r.text
    assert 'value="Via Nuova 3"' in r.text


def test_the_last_address_cannot_be_deleted(client):
    user = make_customer()
    only = Address.objects.get(user=user)
    client.force_login(user)
    assert "Delete</button>" not in client.get(u("account_addresses")).text
    r = client.post(u("account_address_delete", str(only.pk)))
    assert r.status_code == 303
    assert "at least one saved address" in client.get(r["Location"]).text
    assert Address.objects.filter(pk=only.pk).exists()


def test_another_customers_address_is_a_404(client):
    mine, theirs = make_customer(), make_customer()
    foreign = Address.objects.get(user=theirs)
    client.force_login(mine)
    assert client.get(u("account_address_edit", str(foreign.pk))).status_code == 404
    data = {"recipient_name": "x", "street": "y", "cap": "50100", "city": "z", "province": "FI"}
    assert client.post(u("account_address_edit", str(foreign.pk)), data).status_code == 404
    assert client.post(u("account_address_delete", str(foreign.pk))).status_code == 404
    assert client.post(u("account_address_default", str(foreign.pk))).status_code == 404
    foreign.refresh_from_db()
    assert foreign.street == "Via Roma 1"


def test_address_limit_message(client):
    user = make_customer()
    for i in range(9):
        add_address(user, street=f"Via Numero {i}")
    client.force_login(user)
    r = client.get(u("account_addresses"))
    assert r.status_code == 200 and "up to 10 addresses" in r.text
    assert u("account_address_new") not in r.text
    assert client.get(u("account_address_new")).status_code == 409
    data = {"recipient_name": "x", "street": "y", "cap": "50100", "city": "z", "province": "FI"}
    r = client.post(u("account_address_new"), data)
    assert r.status_code == 409 and Address.objects.filter(user=user).count() == 10


def test_writes_need_post(client):
    client.force_login(make_customer())
    pk = Address.objects.first().pk
    assert client.get(u("account_address_delete", str(pk))).status_code == 405
    assert client.get(u("account_address_default", str(pk))).status_code == 405


# --- T73 ---------------------------------------------------------------------------------------
def test_contact_prefills_a_customer(client):
    user = make_customer()
    client.force_login(user)
    html = client.get(u("contact")).text
    assert f'value="{user.email}"' in html and 'value="Maria Rossi"' in html


def test_contact_for_a_guest_is_empty(client):
    html = client.get(u("contact")).text
    assert 'value="Maria Rossi"' not in html
