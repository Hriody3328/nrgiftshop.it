import logging

import pytest
from django.db import DatabaseError, transaction
from django.db.models import ProtectedError

from apps.audit.context import hash_ip
from apps.audit.models import ActivityLog
from apps.audit.services import log_activity

PASSWORD = "pw-Str0ng!pass"


# T07
@pytest.mark.django_db
def test_activity_log_update_and_delete_blocked_by_db():
    entry = log_activity("test.event", actor=None)
    with pytest.raises(DatabaseError), transaction.atomic():
        ActivityLog.objects.filter(pk=entry.pk).update(action="tampered")
    with pytest.raises(DatabaseError), transaction.atomic():
        ActivityLog.objects.filter(pk=entry.pk).delete()
    assert ActivityLog.objects.get(pk=entry.pk).action == "test.event"


@pytest.mark.django_db
def test_user_with_log_rows_cannot_be_deleted(make_user):
    user = make_user("s@example.it", "staff")
    log_activity("test.event", actor=user)
    with pytest.raises(ProtectedError):
        user.delete()


@pytest.mark.django_db
def test_log_activity_object_and_system_actor(make_user):
    user = make_user("s@example.it", "staff")
    entry = log_activity("x.y", obj=user, data={"k": 1})
    assert entry.actor_id is None  # no request: system
    assert (entry.object_type, entry.object_id) == ("accounts.user", str(user.pk))


# T06 (partial) + login / logout entries
@pytest.mark.django_db
def test_failed_login_logged_without_email(client, make_user):
    make_user("secret.person@example.it", "staff", PASSWORD)
    client.post(
        "/accounts/login/",
        {"login": "secret.person@example.it", "password": "wrong"},
        REMOTE_ADDR="203.0.113.9",
    )
    entry = ActivityLog.objects.get(action="auth.login_failed")
    assert entry.actor_id is None
    assert "secret.person" not in str(entry.data)
    assert entry.ip_hash == hash_ip("203.0.113.9")
    assert "203.0.113.9" not in entry.ip_hash


@pytest.mark.django_db
def test_login_and_logout_logged_with_actor(client, make_user):
    user = make_user("s@example.it", "staff", PASSWORD)
    client.post("/accounts/login/", {"login": "s@example.it", "password": PASSWORD})
    assert ActivityLog.objects.filter(action="auth.login", actor=user).count() == 1
    client.post("/accounts/logout/")
    assert ActivityLog.objects.filter(action="auth.logout", actor=user).count() == 1


@pytest.mark.django_db
def test_request_user_is_actor_for_service_calls(client, make_user):
    from django.http import HttpResponse
    from django.test import RequestFactory

    from apps.audit.middleware import AuditContextMiddleware

    user = make_user("s@example.it", "staff")

    def view(request):
        log_activity("test.in_request")
        return HttpResponse("ok")

    request = RequestFactory().get("/", REMOTE_ADDR="198.51.100.4")
    request.user = user
    AuditContextMiddleware(view)(request)
    entry = ActivityLog.objects.get(action="test.in_request")
    assert entry.actor_id == user.pk
    assert entry.ip_hash == hash_ip("198.51.100.4")
    # context is reset after the request
    assert log_activity("test.after").actor_id is None


# T28 (login part)
@pytest.mark.django_db
def test_no_email_in_logs_during_login(client, make_user, caplog):
    make_user("leaky.address@example.it", "staff", PASSWORD)
    with caplog.at_level(logging.DEBUG):
        client.post("/accounts/login/", {"login": "leaky.address@example.it", "password": "bad"})
        client.post("/accounts/login/", {"login": "leaky.address@example.it", "password": PASSWORD})
    assert "leaky.address" not in caplog.text
