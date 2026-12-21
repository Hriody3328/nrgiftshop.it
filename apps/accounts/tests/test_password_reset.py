import re
from datetime import timedelta

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth.hashers import make_password
from django.core.mail import EmailMessage
from django.utils import timezone

from apps.accounts import selectors, services
from apps.accounts.models import User
from apps.audit.models import ActivityLog

pytestmark = pytest.mark.django_db


def _actions(user):
    return list(
        ActivityLog.objects.filter(object_type="accounts.user", object_id=str(user.pk))
        .order_by("id")
        .values_list("action", flat=True)
    )


# U10
def test_u10_reset_link_one_mail_and_sixty_second_limit(owner, staff, mailoutbox, monkeypatch):
    services.send_password_reset_link(staff, actor=owner)
    assert len(mailoutbox) == 1
    assert staff.email in mailoutbox[0].to
    with pytest.raises(services.TooSoonError):
        services.send_password_reset_link(staff, actor=owner)
    assert len(mailoutbox) == 1 and selectors.reset_link_sent_recently(staff.pk)
    later = timezone.now() + timedelta(seconds=61)
    monkeypatch.setattr("apps.accounts.selectors.timezone.now", lambda: later)
    services.send_password_reset_link(staff, actor=owner)
    assert len(mailoutbox) == 2
    assert _actions(staff).count("user.password_reset_requested") == 2


def test_u10_link_works_for_an_unusable_password_and_uses_site_url(
    client, owner, mailoutbox, settings
):
    settings.SITE_URL = "https://shop.example.test"
    user = services.add_staff(actor=owner, email="inv@example.test", full_name="I", language="en")
    assert not user.has_usable_password()
    url = re.search(r"https://shop\.example\.test\S+", mailoutbox[0].body).group(0)
    response = client.get(url.replace("https://shop.example.test", ""), follow=True)
    assert response.status_code == 200
    final = client.post(
        response.request["PATH_INFO"],
        {"password1": "Zx-new-Pass-7421", "password2": "Zx-new-Pass-7421"},
    )
    assert final.status_code in (200, 302)
    user.refresh_from_db()
    assert user.has_usable_password()


def test_u10_inactive_and_customer_refused(owner, staff, customer, mailoutbox):
    services.set_active(staff, False, actor=owner)
    with pytest.raises(services.InactiveUserError):
        services.send_password_reset_link(staff, actor=owner)
    with pytest.raises(services.NotAllowedError):
        services.send_password_reset_link(customer, actor=owner)
    assert len(mailoutbox) == 0


def test_mail_failure_logs_and_raises(owner, staff, monkeypatch):
    def boom(self, *a, **k):
        raise OSError("down")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", boom)
    with pytest.raises(services.MailNotSentError):
        services.send_password_reset_link(staff, actor=owner)
    assert _actions(staff)[-2:] == ["user.password_reset_requested", "user.password_reset_failed"]


def test_reactivation_after_recent_link_still_sends(owner, staff, mailoutbox):
    services.send_password_reset_link(staff, actor=owner)
    services.set_active(staff, False, actor=owner)
    services.set_active(staff, True, actor=owner)
    assert len(mailoutbox) == 2


# U12 public reset page
def test_u12_public_reset_same_answer_known_and_unknown(client, staff, mailoutbox):
    unknown = client.post("/accounts/password/reset/", {"email": "nobody@example.test"})
    assert len(mailoutbox) == 0
    known = client.post("/accounts/password/reset/", {"email": staff.email})
    assert len(mailoutbox) == 1
    assert known.status_code == unknown.status_code == 302
    assert known["Location"] == unknown["Location"]

    def body(response):  # the CSRF token differs per request
        return re.sub(r'(?:content|value)="[A-Za-z0-9]{64}"', "", response.content.decode())

    assert body(client.get(known["Location"])) == body(client.get(unknown["Location"]))
    assert User.objects.get(pk=staff.pk).email == staff.email


# R2 a failed send never blocks the retry
def test_r2_failed_send_then_immediate_retry_is_allowed(owner, staff, monkeypatch, mailoutbox):
    real_send = EmailMessage.send

    def boom(self, *a, **k):
        raise OSError("down")

    monkeypatch.setattr(EmailMessage, "send", boom)
    with pytest.raises(services.MailNotSentError):
        services.send_password_reset_link(staff, actor=owner)
    assert not selectors.reset_link_sent_recently(staff.pk)
    monkeypatch.setattr(EmailMessage, "send", real_send)
    services.send_password_reset_link(staff, actor=owner)
    assert len(mailoutbox) == 1
    with pytest.raises(services.TooSoonError):
        services.send_password_reset_link(staff, actor=owner)


# S3 token hardening
def _key_from_mail(mail) -> str:
    return re.search(r"/accounts/password/reset/key/([^/\s]+)/", mail.body).group(1)


def _check(user, key: str) -> bool:
    from allauth.account.forms import default_token_generator

    return default_token_generator.check_token(user, key.split("-", 1)[1])


def test_s3_generator_is_the_plain_one_and_writes_no_email_rows(staff):
    from allauth.account.forms import default_token_generator

    from apps.accounts.tokens import ResetTokenGenerator

    assert isinstance(default_token_generator, ResetTokenGenerator)
    default_token_generator.make_token(staff)
    assert not EmailAddress.objects.filter(user=staff).exists()


def test_s3_token_is_built_from_the_locked_fresh_row(owner, staff, mailoutbox):
    stale = User.objects.get(pk=staff.pk)
    User.objects.filter(pk=staff.pk).update(password=make_password("Changed-Pass-77"))
    services.send_password_reset_link(stale, actor=owner)
    fresh = User.objects.get(pk=staff.pk)
    assert _check(fresh, _key_from_mail(mailoutbox[0]))
    assert not _check(stale, _key_from_mail(mailoutbox[0]))


def test_s3_link_dies_when_the_password_or_email_changes(owner, staff, mailoutbox):
    services.send_password_reset_link(staff, actor=owner)
    key = _key_from_mail(mailoutbox[0])
    assert _check(User.objects.get(pk=staff.pk), key)
    User.objects.filter(pk=staff.pk).update(email="moved@example.test")
    assert not _check(User.objects.get(pk=staff.pk), key)


def test_s3_stray_email_row_cannot_trigger_a_public_reset(client, staff, mailoutbox):
    EmailAddress.objects.create(
        user=staff, email="old-address@example.test", primary=False, verified=True
    )
    client.post("/accounts/password/reset/", {"email": "old-address@example.test"})
    assert len(mailoutbox) == 0
    client.post("/accounts/password/reset/", {"email": staff.email.upper()})
    assert len(mailoutbox) == 1 and mailoutbox[0].to == [staff.email]


def test_s3_public_reset_ignores_inactive_users(client, owner, staff, mailoutbox):
    services.set_active(staff, False, actor=owner)
    mailoutbox.clear()
    client.post("/accounts/password/reset/", {"email": staff.email})
    assert len(mailoutbox) == 0


def test_s3_public_reset_link_works_end_to_end(client, staff, mailoutbox):
    client.post("/accounts/password/reset/", {"email": staff.email})
    path = re.search(r"http\S*(/accounts/password/reset/key/\S+)", mailoutbox[0].body).group(1)
    response = client.get(path, follow=True)
    assert response.status_code == 200
    final = client.post(
        response.request["PATH_INFO"],
        {"password1": "Zx-new-Pass-7421", "password2": "Zx-new-Pass-7421"},
    )
    assert final.status_code in (200, 302)
    assert User.objects.get(pk=staff.pk).check_password("Zx-new-Pass-7421")
    assert client.get(path, follow=True).status_code == 200  # used link: page, not a crash
    assert not EmailAddress.objects.filter(user=staff).exclude(email=staff.email).exists()


def test_s3_migration_drops_only_stray_email_rows(staff, make_user):
    import importlib

    from django.apps import apps as django_apps

    other = make_user("other@example.test", "staff")
    keep = EmailAddress.objects.create(user=staff, email=staff.email.upper(), primary=True)
    keep2 = EmailAddress.objects.create(user=other, email=other.email, primary=True)
    EmailAddress.objects.create(user=staff, email="stray@example.test", primary=False)
    migration = importlib.import_module("apps.accounts.migrations.0003_drop_stray_email_addresses")
    migration.drop_stray(django_apps, None)
    assert set(EmailAddress.objects.values_list("pk", flat=True)) == {keep.pk, keep2.pk}


# R5 / R6 mail wording
def test_r5_staff_reset_mail_is_english_even_for_an_italian_request(client, staff, mailoutbox):
    client.post(
        "/accounts/password/reset/", {"email": staff.email}, headers={"accept-language": "it"}
    )
    assert len(mailoutbox) == 1
    assert "Reset your NR Gift Shop password" in mailoutbox[0].subject
    assert "Reimposta" not in mailoutbox[0].subject and "Ciao" not in mailoutbox[0].body
    assert "{{" not in mailoutbox[0].body and "{%" not in mailoutbox[0].body


def test_r5_public_reset_mail_english_and_footer_without_site_url(client, staff, mailoutbox):
    client.post(
        "/accounts/password/reset/", {"email": staff.email}, headers={"accept-language": "en"}
    )
    assert mailoutbox[0].subject.endswith("Reset your NR Gift Shop password")
    assert "None" not in mailoutbox[0].body


def test_r6_reactivation_mail_has_its_own_wording(owner, staff, mailoutbox):
    User.objects.filter(pk=staff.pk).update(language="en")
    services.set_active(staff, False, actor=owner)
    mailoutbox.clear()
    services.set_active(staff, True, actor=owner)
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert "reactivated" in mail.subject
    assert "reactivated" in mail.body and "new password" in mail.body
    assert "did not ask" not in mail.body and "ignore" not in mail.body
    User.objects.filter(pk=staff.pk).update(language="it")  # staff mail stays English
    services.set_active(staff, False, actor=owner)
    mailoutbox.clear()
    services.set_active(staff, True, actor=owner)
    assert "reactivated" in mailoutbox[0].subject and "riattivato" not in mailoutbox[0].subject


def test_r5_owner_reset_mail_is_english_even_for_an_italian_session(client, owner, mailoutbox):
    session = client.session
    session["nr_lang"] = "it"
    session.save()
    client.post("/accounts/password/reset/", {"email": owner.email})
    assert len(mailoutbox) == 1
    assert "Reset your NR Gift Shop password" in mailoutbox[0].subject
    assert "Reimposta" not in mailoutbox[0].subject


def test_r5_customer_with_a_password_gets_the_request_language(client, customer, mailoutbox):
    session = client.session
    session["nr_lang"] = "it"
    session.save()
    client.post("/accounts/password/reset/", {"email": customer.email})
    assert len(mailoutbox) == 1
    assert "Reimposta" in mailoutbox[0].subject
    assert "Reset your NR Gift Shop password" not in mailoutbox[0].subject
