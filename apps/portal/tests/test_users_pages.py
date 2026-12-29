"""Users screens (plan-017 Build B: W1-W10, A14)."""

import re
import time

import pytest
from django.core import mail
from django.test import Client
from django.utils import translation

from apps.accounts import services
from apps.accounts.models import Role, User
from apps.audit.models import ActivityLog
from apps.portal import menu
from apps.portal.team import texts

LIST, NEW = "/portal/users/", "/portal/users/new/"
PASSWORD = "pw-Str0ng!pass"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)
TOKEN = re.compile(r'name="token"[^>]*value="([^"]*)"')


@pytest.fixture
def owner(make_user):
    user = make_user("owner@example.test", "owner")
    user.language = "en"
    user.full_name = "Olga Owner"
    user.save(update_fields=["language", "full_name"])
    return user


@pytest.fixture
def owner_client(client, owner):
    client.force_login(owner)
    return client


@pytest.fixture
def staff(make_user):
    user = make_user("staff@example.test", "staff")
    user.full_name = "Sam Staff"
    user.save(update_fields=["full_name"])
    return user


def reauth(client) -> None:
    session = client.session
    session["account_authentication_methods_user"] = session["_auth_user_id"]
    session["account_authentication_methods"] = [
        {"method": "password", "at": time.time(), "reauthenticated": True}
    ]
    session.save()


def edit_url(user) -> str:
    return f"/portal/users/{user.pk}/"


def token_of(client, user) -> str:
    match = TOKEN.search(client.get(edit_url(user)).content.decode()) or re.search(
        r'value="([^"]*)"[^>]*name="token"', client.get(edit_url(user)).content.decode()
    )
    assert match
    return match.group(1)


def profile(client, user, **over) -> dict:
    data = {
        "token": token_of(client, user),
        "full_name": user.full_name,
        "email": user.email,
        "username": user.username or "",
    }
    data.update(over)
    return data


# ---- W1 role matrix ---------------------------------------------------------
@pytest.fixture
def urls(staff):
    return [
        LIST,
        NEW,
        edit_url(staff),
        f"{edit_url(staff)}role/",
        f"{edit_url(staff)}active/",
    ]


@pytest.mark.django_db
def test_anonymous_goes_to_login(client, urls):
    for url in [*urls, f"{edit_url(User.objects.get(role='staff'))}reset-password/"]:
        response = client.get(url)
        assert response.status_code == 302 and "/login" in response["Location"], url


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["customer", "staff"])
def test_customer_and_staff_get_403(client, make_user, urls, role):
    client.force_login(make_user(f"{role}-x@example.test", role))
    for url in urls:
        assert client.get(url).status_code == 403, url
        assert client.post(url, {}).status_code == 403, url
    assert client.post(f"{urls[2]}reset-password/").status_code == 403


@pytest.mark.django_db
def test_owner_gets_200(owner_client, urls):
    for url in urls:
        assert owner_client.get(url).status_code == 200, url


@pytest.mark.django_db
def test_reset_route_is_post_only(owner_client, staff):
    assert owner_client.get(f"{edit_url(staff)}reset-password/").status_code == 405


@pytest.mark.django_db
def test_owner_page_rejects_unknown_methods(owner_client, staff):
    assert owner_client.put(edit_url(staff)).status_code == 405


# ---- W2 list ----------------------------------------------------------------
@pytest.mark.django_db
def test_list_shows_team_not_customers_inactive_last(owner_client, owner, staff, make_user):
    make_user("cust@example.test", "customer")
    off = make_user("off@example.test", "staff")
    off.full_name = "Zed Off"
    off.save(update_fields=["full_name"])
    services.set_active(off, False, actor=owner)
    html = owner_client.get(LIST).content.decode()
    assert "cust@example.test" not in html
    assert "owner@example.test" in html and "staff@example.test" in html
    assert html.count(">You<") == 1
    assert html.index("staff@example.test") < html.index("off@example.test")
    assert "is-off" in html and "<span>New staff</span>" in html
    assert "You are the only user." not in html


CARD = re.compile(
    r'<a class="s-stat is-(\w+)[^"]*"[^>]*>.*?<strong class="s-stat-n">(\d+)</strong>', re.S
)
ROW = re.compile(r'<li class="s-row s-suprow u-row')


@pytest.mark.django_db
def test_list_cards_count_what_each_filter_lists(owner_client, owner, staff, make_user):
    make_user("cust@example.test", "customer")
    off = make_user("off@example.test", "staff")
    off.full_name = "Zed Off"
    off.save(update_fields=["full_name"])
    services.set_active(off, False, actor=owner)
    html = owner_client.get(LIST).content.decode()
    assert dict(CARD.findall(html)) == {"all": "3", "owner": "1", "staff": "2", "inactive": "1"}
    for show, rows in (("owner", 1), ("staff", 2), ("inactive", 1), ("junk", 3)):
        assert len(ROW.findall(owner_client.get(f"{LIST}?show={show}").content.decode())) == rows
    html = owner_client.get(f"{LIST}?q=zed").content.decode()
    assert dict(CARD.findall(html)) == {"all": "1", "owner": "0", "staff": "1", "inactive": "1"}
    assert len(ROW.findall(html)) == 1 and "off@example.test" in html
    html = owner_client.get(f"{LIST}?q=nobody-here").content.decode()
    assert "Nothing matches" in html and "You are the only user." not in html


@pytest.mark.django_db
def test_list_hint_when_only_the_owner_exists(owner_client):
    assert "You are the only user." in owner_client.get(LIST).content.decode()


@pytest.mark.django_db
def test_list_pages_at_fifty(owner_client, owner, make_user):
    for i in range(52):
        User.objects.create_user(f"s{i:02}@example.test", None, role=Role.STAFF)
    assert "?page=2" in owner_client.get(LIST).content.decode()
    assert owner_client.get(f"{LIST}?page=2").status_code == 200
    assert owner_client.get(f"{LIST}?page=junk").status_code == 200


@pytest.mark.django_db
def test_list_queries_do_not_grow(owner_client, owner, django_assert_max_num_queries):
    with django_assert_max_num_queries(9):
        owner_client.get(LIST)
    for i in range(20):
        User.objects.create_user(f"q{i}@example.test", None, role=Role.STAFF)
    with django_assert_max_num_queries(9):
        owner_client.get(LIST)


@pytest.mark.django_db
def test_page_queries_are_capped(owner_client, staff, django_assert_max_num_queries):
    for url in (NEW, edit_url(staff), f"{edit_url(staff)}role/", f"{edit_url(staff)}active/"):
        with django_assert_max_num_queries(12):
            assert owner_client.get(url).status_code == 200


# ---- W3 re-authentication ---------------------------------------------------
@pytest.mark.django_db
def test_new_staff_without_reauth_redirects_and_replays(owner_client):
    data = {"full_name": "Nina New", "email": "nina@example.test", "username": "", "language": "it"}
    response = owner_client.post(NEW, data)
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/reauthenticate/")
    assert not User.objects.filter(email="nina@example.test").exists()
    done = owner_client.post(response["Location"], {"password": PASSWORD})
    assert done.status_code == 302
    assert User.objects.filter(email="nina@example.test", role=Role.STAFF).exists()


@pytest.mark.django_db
def test_invalid_post_after_replay_comes_back_to_the_user_url(owner_client, staff):
    data = profile(owner_client, staff, username="bad name!")
    response = owner_client.post(edit_url(staff), data)
    assert response["Location"].startswith("/accounts/reauthenticate/")
    done = owner_client.post(response["Location"], {"password": PASSWORD})
    # The replay answers 422 on the same page, whose form posts to the explicit user URL.
    assert done.status_code == 422
    assert f'action="{edit_url(staff)}"' in done.content.decode()
    html = owner_client.get(edit_url(staff)).content.decode()
    assert f'action="{edit_url(staff)}"' in html


@pytest.mark.django_db
def test_expired_reauth_creates_nothing_and_keeps_no_password_state(owner_client):
    data = {"full_name": "Nina New", "email": "nina@example.test", "username": "", "language": "it"}
    owner_client.post(NEW, data)
    state = owner_client.session.get("account_reauthentication_state")
    assert state is None or PASSWORD not in str(state)
    assert not User.objects.filter(email="nina@example.test").exists()


@pytest.mark.django_db
def test_users_get_forgets_a_pending_replay(owner_client, staff):
    for url in (LIST, NEW, edit_url(staff), f"{edit_url(staff)}role/", f"{edit_url(staff)}active/"):
        session = owner_client.session
        session["account_reauthentication_state"] = {"x": 1}
        session.save()
        owner_client.get(url)
        assert "account_reauthentication_state" not in owner_client.session


@pytest.mark.django_db
def test_reset_post_needs_reauth(owner_client, staff):
    response = owner_client.post(f"{edit_url(staff)}reset-password/")
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/reauthenticate/")
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_stale_role_with_email_is_409_not_403(owner_client, owner, staff):
    reauth(owner_client)
    data = profile(owner_client, staff, email="moved@example.test")
    services.change_role(staff, Role.OWNER, actor=owner)  # the form was loaded for a staff user
    response = owner_client.post(edit_url(staff), data)
    assert response.status_code == 409
    assert "changed by someone else" in response.content.decode()
    staff.refresh_from_db()
    assert staff.email == "staff@example.test"


@pytest.mark.django_db
def test_list_card_shows_last_sign_in(owner_client, owner, staff):
    html = owner_client.get(LIST).content.decode()
    assert "Last sign-in" in html and "never" in html
    User.objects.filter(pk=staff.pk).update(last_login="2026-03-04T10:00:00Z")
    assert "04/03/2026" in owner_client.get(LIST).content.decode()


@pytest.mark.django_db
def test_users_pages_load_the_settings_stylesheet(owner_client, staff):
    for url in (LIST, NEW, edit_url(staff), f"{edit_url(staff)}role/"):
        html = owner_client.get(url).content.decode()
        assert "portal/settings.css" in html
    assert "portal/users.css" in owner_client.get(LIST).content.decode()  # the list's rows


# ---- W4 create --------------------------------------------------------------
@pytest.mark.django_db
def test_new_staff_form_has_no_password_and_says_invite(owner_client):
    html = owner_client.get(NEW).content.decode()
    assert 'type="password"' not in html
    assert 'name="password' not in html
    assert "An invite link is emailed" in html
    assert 'action="/portal/users/new/"' in html
    assert 'type="file"' not in html
    assert 'form="user-form"' in html


@pytest.mark.django_db
def test_create_staff_sends_invite_and_redirects_to_edit(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        NEW,
        {
            "full_name": "Nina New",
            "email": "Nina@Example.test",
            "username": "nina",
            "language": "it",  # no such field any more: ignored, new staff are English
        },
    )
    user = User.objects.get(email="nina@example.test")
    assert user.language == "en"
    assert response.status_code == 302 and response["Location"] == edit_url(user)
    assert user.role == Role.STAFF and not user.has_usable_password()
    assert len(mail.outbox) == 1
    page = owner_client.get(response["Location"]).content.decode()
    assert "Staff user added" in page


@pytest.mark.django_db
def test_new_and_edit_forms_have_no_language_field(owner_client, staff):
    for url in (NEW, edit_url(staff)):
        html = owner_client.get(url).content.decode()
        assert 'name="language"' not in html, url


@pytest.mark.django_db
def test_edit_keeps_the_stored_language_and_ignores_a_posted_one(owner_client, staff):
    User.objects.filter(pk=staff.pk).update(language="it")
    staff.refresh_from_db()
    reauth(owner_client)
    data = profile(owner_client, staff, full_name="Sam Lang", language="en")
    assert owner_client.post(edit_url(staff), data).status_code == 302
    staff.refresh_from_db()
    assert staff.full_name == "Sam Lang" and staff.language == "it"


@pytest.mark.django_db
def test_create_staff_errors_are_422_next_to_fields(owner_client, staff):
    reauth(owner_client)
    response = owner_client.post(
        NEW,
        {"full_name": "X", "email": staff.email, "username": "ab", "language": "it"},
    )
    assert response.status_code == 422
    html = response.content.decode()
    assert html.count('class="err"') >= 1
    assert "already exists" in html or "3-30" in html
    blank = owner_client.post(NEW, {"full_name": "", "email": "nope", "language": "xx"})
    assert blank.status_code == 422
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_create_staff_mail_failure_is_saved_with_a_warning(owner_client, monkeypatch):
    reauth(owner_client)

    def boom(*args, **kwargs):
        raise OSError("smtp down")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", boom)
    response = owner_client.post(
        NEW, {"full_name": "Nina", "email": "nina@example.test", "language": "en"}
    )
    user = User.objects.get(email="nina@example.test")
    assert response.status_code == 302 and response["Location"] == edit_url(user)
    page = owner_client.get(response["Location"]).content.decode()
    assert "could not be sent" in page and 'class="p-toast warning"' in page


# ---- W5 edit ----------------------------------------------------------------
@pytest.mark.django_db
def test_edit_page_cards(owner_client, owner, staff):
    html = owner_client.get(edit_url(staff)).content.decode()
    assert 'name="email"' in html  # staff email is editable
    for text in ("Profile", "Access", "Recent changes", "Send password reset link"):
        assert text in html
    assert "Make owner" in html and "Deactivate" in html
    own = owner_client.get(edit_url(owner)).content.decode()
    assert 'name="email"' not in own and owner.email in own
    assert "This is you" in own
    assert "Make staff" not in own and "Deactivate" not in own


@pytest.mark.django_db
def test_last_active_owner_shows_a_reason_not_buttons(owner_client, owner):
    other = services.create_owner("o2@example.test", PASSWORD, force=True)
    services.set_active(other, False, actor=owner)
    html = owner_client.get(edit_url(other)).content.decode()
    assert "Reactivate" in html
    services.set_active(other, True, actor=owner)
    services.change_role(other, Role.STAFF, actor=owner)
    # owner views themself: reason line, no buttons
    assert "This is you" in owner_client.get(edit_url(owner)).content.decode()


@pytest.mark.django_db
def test_edit_saves_and_reports_nothing_changed(owner_client, staff):
    reauth(owner_client)
    response = owner_client.post(edit_url(staff), profile(owner_client, staff, full_name="Sam B"))
    assert response.status_code == 302
    staff.refresh_from_db()
    assert staff.full_name == "Sam B"
    assert "Saved." in owner_client.get(edit_url(staff)).content.decode()
    again = owner_client.post(edit_url(staff), profile(owner_client, staff))
    assert again.status_code == 302
    assert "Nothing changed." in owner_client.get(edit_url(staff)).content.decode()
    assert ActivityLog.objects.filter(action="user.profile_updated").count() == 1


@pytest.mark.django_db
def test_edit_staff_email(owner_client, staff):
    reauth(owner_client)
    owner_client.post(edit_url(staff), profile(owner_client, staff, email="new@example.test"))
    staff.refresh_from_db()
    assert staff.email == "new@example.test"


@pytest.mark.django_db
def test_owner_email_is_not_editable(owner_client, owner):
    reauth(owner_client)
    owner_client.post(edit_url(owner), profile(owner_client, owner, email="evil@example.test"))
    owner.refresh_from_db()
    assert owner.email == "owner@example.test"


@pytest.mark.django_db
def test_edit_422_keeps_values(owner_client, staff):
    reauth(owner_client)
    response = owner_client.post(
        edit_url(staff), profile(owner_client, staff, full_name="", username="x y")
    )
    assert response.status_code == 422
    assert 'value="x y"' in response.content.decode()
    taken = owner_client.post(
        edit_url(staff), profile(owner_client, staff, email="owner@example.test")
    )
    assert taken.status_code == 422 and "already exists" in taken.content.decode()


@pytest.mark.django_db
def test_stale_token_is_409_and_keeps_typed_values(owner_client, owner, staff):
    reauth(owner_client)
    data = profile(owner_client, staff, full_name="Typed Name")
    services.update_user(
        staff,
        actor=owner,
        expected_token=data["token"],
        full_name="Someone Else",
        username=None,
        language="it",
    )
    response = owner_client.post(edit_url(staff), data)
    assert response.status_code == 409
    html = response.content.decode()
    assert "changed by someone else" in html and "Typed Name" in html
    staff.refresh_from_db()
    assert staff.full_name == "Someone Else"


@pytest.mark.django_db
def test_recent_changes_have_human_lines_without_pii(owner_client, owner, staff):
    reauth(owner_client)
    owner_client.post(edit_url(staff), profile(owner_client, staff, full_name="Sam B"))
    owner_client.post(f"{edit_url(staff)}role/", {"role": "owner", "confirm": "1"})
    html = owner_client.get(edit_url(staff)).content.decode()
    section = html[html.index("Recent changes") :]
    assert "Profile changed: name" in section
    assert "Role: Staff → Owner" in section
    assert "staff@example.test" not in section and "Sam B" not in section


# ---- W6 role ----------------------------------------------------------------
@pytest.mark.django_db
def test_role_confirm_page_shows_consequences_and_tick(owner_client, staff):
    html = owner_client.get(f"{edit_url(staff)}role/").content.decode()
    assert "Sees cost and profit." in html and "Can refund and reverse payments." in html
    assert "Django admin access" in html
    assert 'name="confirm"' in html and "I understand" in html
    assert f'action="/portal/users/{staff.pk}/role/"' in html


@pytest.mark.django_db
def test_promote_needs_the_tick(owner_client, staff):
    reauth(owner_client)
    url = f"{edit_url(staff)}role/"
    response = owner_client.post(url, {"role": "owner"})
    assert response.status_code == 422 and "Tick the box" in response.content.decode()
    staff.refresh_from_db()
    assert staff.role == Role.STAFF
    done = owner_client.post(url, {"role": "owner", "confirm": "1"})
    assert done.status_code == 302
    staff.refresh_from_db()
    assert staff.role == Role.OWNER and staff.is_staff


@pytest.mark.django_db
def test_demote_needs_no_tick(owner_client, owner):
    other = services.create_owner("o2@example.test", PASSWORD, force=True)
    reauth(owner_client)
    page = owner_client.get(f"{edit_url(other)}role/").content.decode()
    assert 'name="confirm"' not in page
    assert owner_client.post(f"{edit_url(other)}role/", {"role": "staff"}).status_code == 302
    other.refresh_from_db()
    assert other.role == Role.STAFF and not other.is_staff


@pytest.mark.django_db
def test_role_errors_are_409_and_422(owner_client, owner, staff):
    reauth(owner_client)
    own = owner_client.post(f"{edit_url(owner)}role/", {"role": "staff"})
    assert own.status_code == 409 and "own role" in own.content.decode()
    own_get = owner_client.get(f"{edit_url(owner)}role/").content.decode()
    assert "This is you" in own_get and 'name="role"' not in own_get
    bad = owner_client.post(f"{edit_url(staff)}role/", {"role": "customer"})
    assert bad.status_code == 422


@pytest.mark.django_db
def test_owner_cannot_change_their_own_role_from_a_stale_page(owner_client, owner):
    other = services.create_owner("o2@example.test", PASSWORD, force=True)
    reauth(owner_client)
    services.change_role(other, Role.STAFF, actor=owner)
    # `other` is staff now; demote of the only owner (the owner themselves) is a self change
    response = owner_client.post(f"{edit_url(owner)}role/", {"role": "staff"})
    assert response.status_code == 409


@pytest.mark.django_db
def test_inactive_owner_can_be_demoted_by_the_active_one(client, owner):
    other = services.create_owner("o2@example.test", PASSWORD, force=True)
    services.set_active(owner, False, actor=other)
    client.force_login(other)
    reauth(client)
    # the deactivated owner is no longer an active owner: demoting them is allowed
    response = client.post(f"{edit_url(owner)}role/", {"role": "staff"})
    assert response.status_code == 302


# ---- W7 active --------------------------------------------------------------
@pytest.mark.django_db
def test_deactivate_confirm_lists_consequences(owner_client, staff):
    html = owner_client.get(f"{edit_url(staff)}active/").content.decode()
    assert "signed out" in html and "Telegram alerts stop" in html
    assert "new password" in html and 'name="active" value="0"' in html


@pytest.mark.django_db
def test_deactivate_then_reactivate(owner_client, staff):
    reauth(owner_client)
    url = f"{edit_url(staff)}active/"
    assert owner_client.post(url, {"active": "0"}).status_code == 302
    staff.refresh_from_db()
    assert not staff.is_active and not staff.has_usable_password()
    page = owner_client.get(url).content.decode()
    assert 'name="active" value="1"' in page
    assert owner_client.post(url, {"active": "1"}).status_code == 302
    staff.refresh_from_db()
    assert staff.is_active
    assert len(mail.outbox) == 1
    assert owner_client.post(url, {"active": "1"}).status_code == 302  # nothing changed
    assert "Nothing changed." in owner_client.get(edit_url(staff)).content.decode()


@pytest.mark.django_db
def test_active_errors(owner_client, owner, staff):
    reauth(owner_client)
    own = owner_client.post(f"{edit_url(owner)}active/", {"active": "0"})
    assert own.status_code == 409 and "cannot deactivate yourself" in own.content.decode()
    junk = owner_client.post(f"{edit_url(staff)}active/", {"active": "maybe"})
    assert junk.status_code == 422
    own_get = owner_client.get(f"{edit_url(owner)}active/").content.decode()
    assert "This is you" in own_get


@pytest.mark.django_db
def test_deactivated_user_session_ends(owner_client, staff):
    client = Client()
    client.force_login(staff)
    assert client.get("/portal/").status_code == 200
    reauth(owner_client)
    owner_client.post(f"{edit_url(staff)}active/", {"active": "0"})
    assert client.get("/portal/").status_code == 302


# ---- W8 reset ---------------------------------------------------------------
@pytest.mark.django_db
def test_reset_sends_one_mail_then_too_soon(owner_client, staff):
    reauth(owner_client)
    url = f"{edit_url(staff)}reset-password/"
    assert owner_client.post(url).status_code == 302
    assert "Password link sent." in owner_client.get(edit_url(staff)).content.decode()
    assert len(mail.outbox) == 1
    again = owner_client.post(url)
    assert again.status_code == 409 and "less than a minute" in again.content.decode()
    assert len(mail.outbox) == 1


@pytest.mark.django_db
def test_reset_for_inactive_user_is_409(owner_client, owner, staff):
    services.set_active(staff, False, actor=owner)
    reauth(owner_client)
    response = owner_client.post(f"{edit_url(staff)}reset-password/")
    assert response.status_code == 409 and "deactivated" in response.content.decode()
    assert 'reset-password/"' not in owner_client.get(edit_url(staff)).content.decode()


@pytest.mark.django_db
def test_reset_mail_failure_is_a_warning(owner_client, staff, monkeypatch):
    reauth(owner_client)

    def boom(*args, **kwargs):
        raise OSError("smtp down")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", boom)
    response = owner_client.post(f"{edit_url(staff)}reset-password/")
    assert response.status_code == 302
    assert "could not be sent" in owner_client.get(edit_url(staff)).content.decode()


# ---- W9 404 -----------------------------------------------------------------
@pytest.mark.django_db
def test_customer_and_unknown_ids_are_404(owner_client, make_user):
    customer = make_user("cust@example.test", "customer")
    reauth(owner_client)
    for uid in (customer.pk, 999999):
        base = f"/portal/users/{uid}/"
        for suffix in ("", "role/", "active/"):
            assert owner_client.get(base + suffix).status_code == 404, base + suffix
            assert owner_client.post(base + suffix, {}).status_code == 404, base + suffix
        assert owner_client.post(base + "reset-password/").status_code == 404
    assert User.objects.get(pk=customer.pk).role == Role.CUSTOMER


# ---- CSP, menu, forms, Italian ----------------------------------------------
@pytest.mark.django_db
def test_no_inline_code_and_explicit_actions(owner_client, owner, staff):
    for url in (LIST, NEW, edit_url(staff), f"{edit_url(staff)}role/", f"{edit_url(staff)}active/"):
        html = owner_client.get(url).content.decode()
        assert not INLINE_SCRIPT.search(html), url
        assert not STYLE_ATTR.search(html), url
        assert "hx-on" not in html and "hx-post" not in html and "onclick=" not in html, url
        assert 'type="file"' not in html and 'type="password"' not in html, url
        for action in re.findall(r'<form[^>]*\saction="([^"]*)"', html):
            if "logout" in action or "language" in action:
                continue
            assert action.startswith("/portal/users/") and "?" not in action, (url, action)
        assert "settings.css" in html


@pytest.mark.django_db
def test_menu_shows_users_to_owner_only(client, make_user):
    item = next(i for i in menu.all_items() if i.key == "users")
    assert item.path == "/portal/users/"
    client.force_login(make_user("o@example.test", "owner"))
    assert 'href="/portal/users/"' in client.get("/portal/").content.decode()
    client.force_login(make_user("s@example.test", "staff"))
    assert 'href="/portal/users/"' not in client.get("/portal/").content.decode()


@pytest.mark.django_db
def test_pages_render_in_english_even_for_an_italian_user(client, make_user):
    user = make_user("it-owner@example.test", "owner")  # stored language is Italian
    assert user.language == "it"
    client.force_login(user)
    listing = client.get(LIST).content.decode()
    assert "New staff" in listing and "Nuovo membro" not in listing
    staff = make_user("it-staff@example.test", "staff")
    page = client.get(f"/portal/users/{staff.pk}/role/").content.decode()
    assert "Capisco" not in page and "I understand" in page


@pytest.mark.django_db
def test_every_team_error_message_is_translated(make_user):
    owner = make_user("owner@example.test", "owner")
    staff = make_user("staff@example.test", "staff")
    customer = make_user("cust@example.test", "customer")
    translation.activate("en")
    seen: list[str] = []

    def collect(call) -> None:
        try:
            call()
        except services.InvalidUserInputError as exc:
            seen.extend(exc.errors.values())
        except services.TeamError as exc:
            seen.append(str(exc))

    other = services.create_owner("o2@example.test", PASSWORD, force=True)
    collect(lambda: services.change_role(owner, Role.STAFF, actor=owner))
    collect(lambda: services.set_active(owner, False, actor=owner))
    collect(lambda: services.change_role(staff, "weird", actor=owner))
    collect(lambda: services.change_role(staff, Role.OWNER, actor=staff))
    collect(lambda: services.change_role(customer, Role.OWNER, actor=owner))
    collect(lambda: services.change_role(User(pk=999999), Role.OWNER, actor=owner))
    collect(lambda: services.send_password_reset_link(staff, actor=owner))
    collect(lambda: services.send_password_reset_link(staff, actor=owner))
    services.set_active(staff, False, actor=owner)
    collect(lambda: services.send_password_reset_link(staff, actor=owner))
    services.set_active(staff, True, actor=owner)
    services.set_active(other, False, actor=owner)
    collect(lambda: services.add_staff(actor=owner, email="", full_name="", language="xx"))
    collect(
        lambda: services.add_staff(
            actor=owner, email=staff.email, full_name="N", language="it", username="a b"
        )
    )
    collect(
        lambda: services.add_staff(
            actor=owner, email="n@example.test", full_name="N", language="it", username=other.email
        )
    )
    token = "stale"
    collect(
        lambda: services.update_user(
            staff, actor=owner, expected_token=token, full_name="x", username=None, language="it"
        )
    )
    from apps.accounts import selectors

    collect(
        lambda: services.update_user(
            staff,
            actor=owner,
            expected_token=selectors.user_edit_token(staff),
            full_name="x",
            username=None,
            language="it",
            email=None,
        )
    )
    collect(
        lambda: services.update_user(
            owner,
            actor=owner,
            expected_token=selectors.user_edit_token(owner),
            full_name="x",
            username=None,
            language="it",
            email="o@example.test",
        )
    )
    collect(
        lambda: services.update_user(
            staff,
            actor=owner,
            expected_token=selectors.user_edit_token(staff),
            full_name="x",
            username="taken-name",
            language="it",
            email="not-an-email",
        )
    )
    # the lone-owner rule
    services.set_active(other, True, actor=owner)
    services.change_role(other, Role.STAFF, actor=owner)
    collect(lambda: services.set_active(owner, False, actor=other))
    translation.deactivate()
    assert len(set(seen)) >= 10
    with translation.override("it"):
        untranslated = sorted({m for m in seen if texts.translate(m) == m})
    assert untranslated == []
    for msg in texts.STATIC:
        with translation.override("it"):
            assert texts.translate(msg) != msg, msg


# ---- A8 allauth pages used by the flows --------------------------------------
@pytest.mark.django_db
def test_login_page_links_to_password_reset(client):
    html = client.get("/accounts/login/").content.decode()
    assert ('href="/accounts/password/reset/"' in html) and (
        "Forgot password?" in html or "Password dimenticata?" in html
    )


@pytest.mark.django_db
def test_auth_pages_render_in_the_portal_layout(client, owner, staff):
    from allauth.account.forms import default_token_generator
    from allauth.account.utils import user_pk_to_url_str

    key = f"{user_pk_to_url_str(staff)}-{default_token_generator.make_token(staff)}"
    # Plan-007 section 2.3: anonymous visitors on the staff login and 2FA get the portal layout ...
    for url in ["/accounts/login/", "/accounts/2fa/"]:
        response = client.get(url, follow=True)
        assert response.status_code == 200, url
        html = response.content.decode()
        assert "portal.css" in html and "<h1" in html, url
        assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html), url
    # ... and on the reset pages the storefront one.
    anon = [
        "/accounts/password/reset/",
        "/accounts/password/reset/done/",
        "/accounts/password/reset/key/done/",
        f"/accounts/password/reset/key/{key}/",
    ]
    for url in anon:
        response = client.get(url, follow=True)
        assert response.status_code == 200, url
        html = response.content.decode()
        assert "storefront/css/account.css" in html and "<h1" in html, url
        assert "portal.css" not in html, url
        assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html), url
    client.force_login(owner)
    html = client.get("/accounts/reauthenticate/").content.decode()
    assert 'name="password"' in html and "portal.css" in html
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


# ---- dialogs (owner 2026-12-29) ----------------------------------------------
MODAL = {"HTTP_HX_REQUEST": "true"}


@pytest.mark.django_db
def test_role_and_active_open_in_the_dialog(owner_client, staff):
    """The user page opens Make owner / Deactivate in the dialog (`?modal=1`); the GET needs no
    password, as on the full page."""
    page = owner_client.get(edit_url(staff)).content.decode()
    assert f'hx-get="{edit_url(staff)}role/?modal=1"' in page
    assert f'hx-get="{edit_url(staff)}active/?modal=1"' in page
    assert 'id="pe-modal"' in page and 'data-pe-form="user-form"' in page
    for suffix in ("role/", "active/"):
        html = owner_client.get(f"{edit_url(staff)}{suffix}?modal=1", **MODAL).content.decode()
        assert "<html" not in html and 'id="pe-modal-title"' in html
        assert f'hx-post="{edit_url(staff)}{suffix}?modal=1"' in html


@pytest.mark.django_db
def test_dialog_post_asks_for_the_password_and_keeps_nothing(owner_client, staff):
    url = f"{edit_url(staff)}role/?modal=1"
    response = owner_client.post(url, {"role": "owner", "confirm": "1"}, **MODAL)
    html = response.content.decode()
    assert response.status_code == 200 and 'name="password"' in html and "<html" not in html
    assert User.objects.get(pk=staff.pk).role == Role.STAFF
    assert "account_reauthentication_state" not in owner_client.session


@pytest.mark.django_db
def test_dialog_change_moves_to_the_user_page(owner_client, staff):
    reauth(owner_client)
    url = f"{edit_url(staff)}active/?modal=1"
    response = owner_client.post(url, {"active": "0"}, **MODAL)
    assert response.status_code == 204 and edit_url(staff) in response["HX-Location"]
    assert not User.objects.get(pk=staff.pk).is_active
    refused = owner_client.post(
        f"{edit_url(staff)}role/?modal=1", {"role": "owner"}, **MODAL
    )  # no tick
    assert refused.status_code == 422 and "Tick the box to confirm." in refused.content.decode()


@pytest.mark.django_db
def test_recent_changes_leave_out_sign_ins(owner_client, owner, staff):
    """The timeline shows changes; the last sign-in has its own line (owner 2026-12-29)."""
    ActivityLog.objects.create(
        actor=staff, action="auth.login", object_type="accounts.user", object_id=str(staff.pk)
    )
    html = owner_client.get(edit_url(staff)).content.decode()
    assert "auth.login" not in html[html.index("Recent changes") :]
