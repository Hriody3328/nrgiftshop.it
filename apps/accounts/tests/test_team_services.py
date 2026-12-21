import json
import threading

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth.hashers import make_password
from django.core.exceptions import PermissionDenied
from django.db import connection

from apps.accounts import hooks, selectors, services
from apps.accounts.actors import SYSTEM
from apps.accounts.adapters import ClosedAccountAdapter
from apps.accounts.models import User
from apps.audit.models import ActivityLog

pytestmark = pytest.mark.django_db


def _token(user):
    return selectors.user_edit_token(User.objects.get(pk=user.pk))


def _edit(user, actor, **over):
    fresh = User.objects.get(pk=user.pk)
    args = {
        "expected_token": selectors.user_edit_token(fresh),
        "full_name": fresh.full_name or "Name",
        "username": fresh.username,
        "language": fresh.language,
    }
    args.update(over)
    return services.update_user(user, actor=actor, **args)


def _actions(user):
    return list(
        ActivityLog.objects.filter(object_type="accounts.user", object_id=str(user.pk))
        .order_by("id")
        .values_list("action", flat=True)
    )


# U1 owner-only, every service
def test_u1_only_an_active_owner_can_use_each_service(owner, staff, customer, make_user):
    target = make_user("t@example.test", "staff")
    gone = make_user("gone@example.test", "owner")
    User.objects.filter(pk=gone.pk).update(is_active=False)
    gone.refresh_from_db()
    for actor in (staff, customer, gone, None, "x"):
        with pytest.raises(services.NotAllowedError):
            services.add_staff(actor=actor, email="n@example.test", full_name="N", language="it")
        with pytest.raises(services.NotAllowedError):
            _edit(target, actor)
        with pytest.raises(services.NotAllowedError):
            services.change_role(target, "owner", actor=actor)
        with pytest.raises(services.NotAllowedError):
            services.set_active(target, False, actor=actor)
        with pytest.raises(services.NotAllowedError):
            services.send_password_reset_link(target, actor=actor)
    assert not User.objects.filter(email="n@example.test").exists()
    target.refresh_from_db()
    assert target.role == "staff" and target.is_active


# U2 last owner, even by SYSTEM
def test_u2_last_owner_cannot_be_demoted_or_deactivated(owner, owner2):
    services.change_role(owner2, "staff", actor=SYSTEM)
    with pytest.raises(services.LastOwnerError):
        services.change_role(owner, "staff", actor=SYSTEM)
    with pytest.raises(services.LastOwnerError):
        services.set_active(owner, False, actor=SYSTEM)
    owner.refresh_from_db()
    assert owner.role == "owner" and owner.is_active and owner.is_staff


def test_u2_two_owners_one_can_go(owner, owner2):
    assert services.change_role(owner2, "staff", actor=owner) is True
    owner2.refresh_from_db()
    assert owner2.role == "staff" and owner2.is_staff is False


def test_u2_legacy_helpers_keep_the_last_owner(owner):
    with pytest.raises(services.LastOwnerError):
        services.set_role(owner, "staff")
    with pytest.raises(services.LastOwnerError):
        services.deactivate_user(owner)


# U3 self change
def test_u3_nobody_changes_themselves(owner, owner2):
    with pytest.raises(services.SelfChangeError):
        services.change_role(owner, "staff", actor=owner)
    with pytest.raises(services.SelfChangeError):
        services.set_active(owner, False, actor=owner)
    assert services.change_role(owner, "owner", actor=owner) is False  # same state is a no-op


# U4 actor demoted in between
def test_u4_actor_demoted_before_the_lock_is_refused(owner, owner2, staff):
    stale_owner2 = User.objects.get(pk=owner2.pk)  # still thinks it is an owner
    services.change_role(owner2, "staff", actor=owner)
    with pytest.raises(services.NotAllowedError):
        services.change_role(staff, "owner", actor=stale_owner2)


# U5 role flips is_staff, logs `from`
def test_u5_promote_and_demote_flip_is_staff(owner, staff):
    services.change_role(staff, "owner", actor=owner)
    staff.refresh_from_db()
    assert staff.role == "owner" and staff.is_staff is True
    services.change_role(staff, "staff", actor=owner)
    staff.refresh_from_db()
    assert staff.role == "staff" and staff.is_staff is False
    rows = ActivityLog.objects.filter(action="user.role_changed", object_id=str(staff.pk))
    assert [r.data for r in rows.order_by("id")] == [
        {"from": "staff", "role": "owner"},
        {"from": "owner", "role": "staff"},
    ]
    assert services.change_role(staff, "staff", actor=owner) is False
    assert rows.count() == 2


# U6 deactivate: idempotent (the Telegram unlink is tested in apps/notify, layers forbid the import)
def test_u6_deactivate_is_idempotent(owner, staff):
    assert services.set_active(staff, False, actor=owner) is True
    assert services.set_active(staff, False, actor=owner) is False
    assert _actions(staff).count("user.deactivated") == 1
    staff.refresh_from_db()
    assert not staff.has_usable_password()


def test_u6_hook_is_called_inside_the_transaction(owner, staff):
    seen = []
    hooks.register_user_deactivated(seen.append)
    services.set_active(staff, False, actor=owner)
    assert seen == [staff.pk]


# U7 / U7b sessions
def test_u7_deactivated_user_session_ends(client, owner, staff):
    client.force_login(staff)
    assert client.get("/portal/").status_code == 200
    services.set_active(staff, False, actor=owner)
    response = client.get("/portal/")
    assert response.status_code == 302 and "login" in response["Location"]


def test_u7b_reactivation_does_not_revive_old_session(client, owner, staff, mailoutbox):
    client.force_login(staff)
    services.set_active(staff, False, actor=owner)
    services.set_active(staff, True, actor=owner)
    assert len(mailoutbox) == 1  # the reset link
    response = client.get("/portal/")
    assert response.status_code == 302 and "login" in response["Location"]
    staff.refresh_from_db()
    assert staff.is_active and not staff.has_usable_password()
    assert _actions(staff)[-2:] == ["user.reactivated", "user.password_reset_requested"]


# U8 add_staff
def test_u8_add_staff_sends_one_invite_and_no_password(owner, mailoutbox):
    user = services.add_staff(
        actor=owner, email="New@Example.test", full_name="Nina", language="en", username="nina"
    )
    assert user.role == "staff" and user.is_staff is False and user.email == "new@example.test"
    assert not user.has_usable_password()
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.to == ["new@example.test"] and "/accounts/password/reset/key/" in mail.body
    assert "Welcome" in mail.subject and "nina" in mail.body
    with pytest.raises(TypeError):
        services.add_staff(  # type: ignore[call-arg]
            actor=owner, email="x@example.test", full_name="X", language="it", password="abc"
        )


def test_u8_add_staff_invite_is_english_even_for_an_italian_language(owner, mailoutbox):
    services.add_staff(actor=owner, email="it@example.test", full_name="Luca", language="it")
    assert "Welcome" in mailoutbox[0].subject and "Benvenuto" not in mailoutbox[0].subject
    assert "Ciao" not in mailoutbox[0].body


def test_u8_add_staff_duplicates_and_bad_input(owner, staff, mailoutbox):
    with pytest.raises(services.InvalidUserInputError) as exc:
        services.add_staff(actor=owner, email="STAFF@example.test", full_name="X", language="it")
    assert "email" in exc.value.errors
    services.add_staff(
        actor=owner, email="a@example.test", full_name="A", language="it", username="Anna"
    )
    with pytest.raises(services.InvalidUserInputError) as exc:
        services.add_staff(
            actor=owner, email="b@example.test", full_name="B", language="it", username="anna"
        )
    assert "username" in exc.value.errors
    with pytest.raises(services.InvalidUserInputError) as exc:
        services.add_staff(actor=owner, email="nope", full_name="", language="xx", username="a b")
    assert set(exc.value.errors) == {"email", "full_name", "language", "username"}
    assert len(mailoutbox) == 1
    assert not User.objects.filter(email="b@example.test").exists()


def test_u8_invite_mail_failure_keeps_the_user(owner, monkeypatch):
    def boom(self, *a, **k):
        raise OSError("smtp down")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", boom)
    with pytest.raises(services.MailNotSentError) as exc:
        services.add_staff(actor=owner, email="m@example.test", full_name="M", language="it")
    assert exc.value.user is not None and User.objects.filter(email="m@example.test").exists()
    assert "user.password_reset_failed" in _actions(exc.value.user)


# U9 stale token, no PII in logs
def test_u9_stale_token_is_409_and_log_has_no_pii(owner, staff):
    token = _token(staff)
    services.update_user(
        staff,
        actor=owner,
        expected_token=token,
        full_name="Marta Rossi",
        username="marta",
        language="en",
        email="marta.rossi@example.test",
    )
    with pytest.raises(services.StaleUserError):
        services.update_user(
            staff,
            actor=owner,
            expected_token=token,
            full_name="Other",
            username=None,
            language="it",
        )
    blob = json.dumps(list(ActivityLog.objects.values_list("data", flat=True)))
    assert "@" not in blob and "Marta" not in blob and "marta" not in blob
    row = ActivityLog.objects.get(action="user.profile_updated")
    assert set(row.data["fields"]) == {"full_name", "username", "language", "email"}
    assert row.data["language"] == "en"
    assert services.StaleUserError.status == 409 and services.InvalidUserInputError.status == 422


def test_u9_update_user_noop_and_validation(owner, staff, make_user):
    assert _edit(staff, owner, full_name="Same") is True
    assert _edit(staff, owner, full_name="Same") is False
    with pytest.raises(services.InvalidUserInputError) as exc:
        _edit(staff, owner, full_name="", username="a b", language="zz")
    assert set(exc.value.errors) == {"full_name", "username", "language"}
    other = make_user("other@example.test", "staff")
    with pytest.raises(services.InvalidUserInputError) as exc:
        _edit(staff, owner, email=other.email.upper())
    assert "email" in exc.value.errors
    with pytest.raises(services.StaleUserError):  # an owner's email is not edited here
        _edit(owner, owner, email="new@example.test")


def test_r4_token_covers_the_role_and_a_role_change_is_stale_not_forbidden(owner, staff):
    before = _token(staff)
    token_args = {"full_name": "N", "username": None, "language": "it", "email": "n@example.test"}
    services.change_role(staff, "owner", actor=owner)
    assert _token(staff) != before
    with pytest.raises(services.StaleUserError):  # form loaded while staff
        services.update_user(staff, actor=owner, expected_token=before, **token_args)
    with pytest.raises(services.StaleUserError):  # fresh token but an owner's email
        services.update_user(staff, actor=owner, expected_token=_token(staff), **token_args)
    assert User.objects.get(pk=staff.pk).email == "staff@example.test"


def test_r10_email_change_notifies_the_old_address_only(owner, staff, mailoutbox):
    User.objects.filter(pk=staff.pk).update(language="it")
    _edit(staff, owner, email="fresh@example.test")
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.to == ["staff@example.test"]
    assert "password/reset" not in mail.body and "/accounts/" not in mail.body
    assert "changed" in mail.subject and "cambiata" not in mail.subject  # staff mail is English
    assert "fresh@example.test" not in mail.body


def test_r10_notice_failure_does_not_fail_the_edit(owner, staff, monkeypatch, caplog):
    def boom(self, *a, **k):
        raise OSError("down")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", boom)
    assert _edit(staff, owner, email="fresh@example.test") is True
    assert User.objects.get(pk=staff.pk).email == "fresh@example.test"
    assert "staff@example.test" not in caplog.text and "fresh@example.test" not in caplog.text


def test_s4_reactivation_makes_the_password_unusable(owner, staff):
    services.set_active(staff, False, actor=owner)
    User.objects.filter(pk=staff.pk).update(password=make_password("Old-Pass-1234"))
    services.set_active(staff, True, actor=owner)
    fresh = User.objects.get(pk=staff.pk)
    assert fresh.is_active and not fresh.has_usable_password()


def test_s1_stale_request_user_cannot_overwrite_owner_changes(owner, staff):
    adapter = ClosedAccountAdapter()
    stale = User.objects.get(pk=staff.pk)
    services.set_active(staff, False, actor=owner)
    with pytest.raises(PermissionDenied):
        adapter.set_password(stale, "Zx-new-Pass-7421")
    assert not User.objects.get(pk=staff.pk).is_active
    assert not User.objects.get(pk=staff.pk).has_usable_password()


def test_s1_set_password_writes_only_the_password(owner, staff):
    adapter = ClosedAccountAdapter()
    stale = User.objects.get(pk=staff.pk)
    services.change_role(staff, "owner", actor=owner)
    _edit(staff, owner, full_name="Renamed")
    adapter.set_password(stale, "Zx-new-Pass-7421")
    fresh = User.objects.get(pk=staff.pk)
    assert fresh.check_password("Zx-new-Pass-7421")
    assert fresh.role == "owner" and fresh.is_staff and fresh.full_name == "Renamed"


def test_s1_set_password_refuses_a_changed_hash(staff):
    adapter = ClosedAccountAdapter()
    stale = User.objects.get(pk=staff.pk)
    User.objects.filter(pk=staff.pk).update(password=make_password("Another-Pass-9"))
    with pytest.raises(PermissionDenied):
        adapter.set_password(stale, "Zx-new-Pass-7421")


# U11 team_list
def test_u11_team_list_excludes_customers_with_fixed_queries(
    owner, staff, customer, make_user, django_assert_num_queries
):
    User.objects.filter(pk=staff.pk).update(full_name="Zed")
    with django_assert_num_queries(1):
        first = list(selectors.team_list())
    for i in range(6):
        make_user(f"more{i}@example.test", "staff")
    with django_assert_num_queries(1):
        second = list(selectors.team_list())
    assert customer not in first and customer not in second
    assert first[0] == owner and len(second) == 8
    services.set_active(staff, False, actor=owner)
    assert list(selectors.team_list())[-1] == staff  # inactive last


def test_selectors_helpers(owner, staff, customer):
    assert selectors.team_member(customer.pk) is None
    assert selectors.team_member(staff.pk) == staff
    assert selectors.active_owner_count() == 1
    services.change_role(staff, "owner", actor=owner)
    history = selectors.user_history(staff.pk, limit=10)
    assert [h.action for h in history] == ["user.role_changed", "user.staff_created"]
    assert history[0].actor == owner


# U15 email change closes the old address
def test_u15_email_change_drops_allauth_rows(client, owner, staff, mailoutbox):
    EmailAddress.objects.create(user=staff, email=staff.email, primary=True, verified=True)
    _edit(staff, owner, email="fresh@example.test")
    mailoutbox.clear()  # the notice to the old address is tested on its own
    assert not EmailAddress.objects.filter(user=staff).exists()
    client.post("/accounts/password/reset/", {"email": "staff@example.test"})
    assert len(mailoutbox) == 0
    client.post("/accounts/password/reset/", {"email": "fresh@example.test"})
    assert len(mailoutbox) == 1
    user = User.objects.get(pk=staff.pk)
    user.set_password("Zx-new-Pass-7421")
    user.save(update_fields=["password"])
    assert client.login(username="fresh@example.test", password="Zx-new-Pass-7421")
    client.logout()
    assert not client.login(username="staff@example.test", password="Zx-new-Pass-7421")


# U14
@pytest.mark.parametrize("method", ["get", "post"])
def test_u14_accounts_email_is_404(client, staff, method):
    assert getattr(client, method)("/accounts/email/").status_code == 404
    client.force_login(staff)
    assert getattr(client, method)("/accounts/email/").status_code == 404


# U16 customer targets
def test_u16_customer_target_is_refused(owner, customer):
    with pytest.raises(services.NotAllowedError):
        services.change_role(customer, "owner", actor=owner)
    with pytest.raises(services.NotAllowedError):
        services.set_active(customer, False, actor=owner)
    with pytest.raises(services.NotAllowedError):
        _edit(customer, owner)
    with pytest.raises(services.NotAllowedError):
        services.send_password_reset_link(customer, actor=owner)
    customer.refresh_from_db()
    assert customer.role == "customer" and customer.is_active and customer.is_staff is False


def test_unknown_target_and_bad_role(owner):
    with pytest.raises(services.UserNotFoundError):
        services.change_role(User(pk=999999), "owner", actor=owner)
    with pytest.raises(services.InvalidUserInputError):
        services.change_role(owner, "customer", actor=SYSTEM)


# registry
def test_hook_registration_is_idempotent():
    saved = hooks.registered_hooks()

    def fn(user_id: int) -> None:
        return None

    hooks.register_user_deactivated(fn)
    hooks.register_user_deactivated(fn)
    assert hooks.registered_hooks().count(fn) == 1
    hooks.restore_hooks(saved)
    assert fn not in hooks.registered_hooks()


@pytest.mark.django_db(transaction=True)
def test_u2b_two_owners_demote_each_other_concurrently():
    a = services.create_owner("a@example.test", "pw-Str0ng!pass", force=True)
    b = services.create_owner("b@example.test", "pw-Str0ng!pass", force=True)
    barrier = threading.Barrier(2)
    results: list[str] = []

    def worker(actor, target):
        try:
            barrier.wait()
            services.change_role(target, "staff", actor=actor)
            results.append("ok")
        except Exception as exc:
            results.append(type(exc).__name__)
        finally:
            connection.close()

    threads = [
        threading.Thread(target=worker, args=(a, b)),
        threading.Thread(target=worker, args=(b, a)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["NotAllowedError", "ok"]
    assert User.objects.filter(role="owner", is_active=True).count() == 1
