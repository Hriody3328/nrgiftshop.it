"""Customers pages and Mark / Remove Verified (plan-008 F19, T58, T59)."""

# ruff: noqa: F403, F405

import pytest
from django.urls import reverse

from apps.accounts.models import CustomerProfile
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders.tests.svc import make_customer
from apps.portal.orders import formage

from .orders_fixtures import *

pytestmark = pytest.mark.django_db


def verified_url(user, action):
    return reverse("portal:customer_verified", kwargs={"user_id": user.pk, "action": action})


def detail_url(user):
    return reverse("portal:customer_detail", kwargs={"user_id": user.pk})


def flag(user) -> bool:
    return CustomerProfile.objects.get(user=user).verified


def issued(client, user, action) -> str:
    return client.get(verified_url(user, action)).context["issued"]


def test_access(client, customer_client, owner_client, staff_client):
    url = reverse("portal:customers")
    assert client.get(url).status_code == 302
    assert customer_client.get(url).status_code == 403
    assert owner_client.get(url).status_code == 200
    assert staff_client.get(url).status_code == 200


def test_list_search_chips_and_empty(owner_client):
    ver = make_customer(verified=True)
    reg = make_customer()
    url = reverse("portal:customers")
    html = owner_client.get(url).content.decode()
    assert ver.email in html and reg.email in html and "Verified" in html
    only = owner_client.get(url, {"level": "verified"}).content.decode()
    assert ver.email in only and reg.email not in only
    hit = owner_client.get(url, {"q": reg.email}, HTTP_HX_REQUEST="true")
    assert reg.email in hit.content.decode() and "<html" not in hit.content.decode()
    assert "Nothing matches" in owner_client.get(url, {"q": "zzzz-none"}).content.decode()


def test_list_query_count(owner_client, stocked, django_assert_num_queries):
    for _ in range(5):
        make_customer()
    url = reverse("portal:customers")
    owner_client.get(url)  # warm
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as few:
        owner_client.get(url)
    for _ in range(15):
        make_customer()
    with CaptureQueriesContext(connection) as many:
        owner_client.get(url)
    assert len(many) == len(few) <= 8


def test_detail_staff_sees_no_reasons_owner_does(owner, owner_client, staff_client):
    from apps.orders.services.verified import owner_grant_verified, owner_revoke_verified

    user = make_customer()
    owner_grant_verified(user.pk, actor=owner, reason="top-secret-grant")
    owner_revoke_verified(user.pk, actor=owner, reason="top-secret-revoke")
    staff_html = staff_client.get(detail_url(user)).content.decode()
    assert "top-secret" not in staff_html and "Verified removed" in staff_html
    assert "Mark as Verified" not in staff_html and "Remove Verified" not in staff_html
    owner_html = owner_client.get(detail_url(user)).content.decode()
    assert "top-secret-grant" in owner_html and "top-secret-revoke" in owner_html
    assert "Mark as Verified" in owner_html


def test_detail_query_count(owner_client, django_assert_max_num_queries):
    user = make_customer(verified=True)
    with django_assert_max_num_queries(10):
        assert owner_client.get(detail_url(user)).status_code == 200


def test_non_customers_and_erased_are_404(owner_client, owner, staff):
    from django.utils import timezone

    erased = make_customer()
    erased.is_active = False
    erased.erased_at = timezone.now()
    erased.save(update_fields=["is_active", "erased_at"])
    for target in (owner, staff, erased):
        assert owner_client.get(detail_url(target)).status_code == 404
    assert (
        owner_client.get(reverse("portal:customer_detail", kwargs={"user_id": 0})).status_code
        == 404
    )
    reauth(owner_client)
    assert owner_client.get(verified_url(staff, "grant")).status_code == 404


def test_verified_forbidden_for_staff_and_customers(staff_client, customer_client, client):
    user = make_customer()
    assert staff_client.get(verified_url(user, "grant")).status_code == 403
    assert staff_client.post(verified_url(user, "grant"), {"reason": "x"}).status_code == 403
    assert customer_client.get(verified_url(user, "grant")).status_code == 403
    assert client.get(verified_url(user, "grant")).status_code == 302
    assert not flag(user)


def test_stale_owner_goes_to_the_password_first(owner_client):
    user = make_customer()
    stale(owner_client)
    response = owner_client.get(verified_url(user, "grant"))
    assert response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]


def test_mark_verified_end_to_end(owner_client):
    user = make_customer()
    reauth(owner_client)
    token = issued(owner_client, user, "grant")
    empty = owner_client.post(verified_url(user, "grant"), {"reason": " ", "issued": token})
    assert empty.status_code == 422 and not flag(user)
    token = issued(owner_client, user, "grant")
    response = owner_client.post(
        verified_url(user, "grant"), {"reason": "regular buyer", "issued": token}
    )
    assert response.status_code == 303 and response["Location"] == detail_url(user)
    assert flag(user)
    assert ActivityLog.objects.get(action="customer.verified_granted").data["reason"] == (
        "regular buyer"
    )
    assert NotificationOutbox.objects.filter(template="customer_verified").count() == 1
    # the same POST again (a replay) writes nothing more
    again = owner_client.post(
        verified_url(user, "grant"), {"reason": "regular buyer", "issued": token}
    )
    assert again.status_code == 303
    assert NotificationOutbox.objects.filter(template="customer_verified").count() == 1


def test_remove_verified_end_to_end(owner_client):
    user = make_customer(verified=True)
    reauth(owner_client)
    token = issued(owner_client, user, "revoke")
    response = owner_client.post(
        verified_url(user, "revoke"), {"reason": "chargeback", "issued": token}
    )
    assert response.status_code == 303 and not flag(user)
    row = ActivityLog.objects.get(action="customer.verified_revoked")
    assert row.data == {"reason": "chargeback"}
    assert not NotificationOutbox.objects.filter(template="customer_verified").exists()
    page = owner_client.get(detail_url(user)).content.decode()
    assert "chargeback" in page


def test_wrong_state_is_not_possible(owner_client):
    user = make_customer(verified=True)
    reauth(owner_client)
    response = owner_client.get(verified_url(user, "grant"))
    assert response.status_code == 303


def test_a_form_without_or_with_a_foreign_token_writes_nothing(owner_client):
    user = make_customer()
    other = make_customer()
    reauth(owner_client)
    for token in (
        "",
        "junk",
        issued(owner_client, other, "grant"),
        formage.issue("customer-verified", f"{user.pk}:revoke"),
    ):
        owner_client.post(verified_url(user, "grant"), {"reason": "x", "issued": token})
    assert not flag(user)


def test_a_form_issued_before_the_latest_password_writes_nothing(owner_client):
    user = make_customer()
    reauth(owner_client)
    token = issued(owner_client, user, "grant")
    import time

    time.sleep(0.05)
    reauth(owner_client)  # a newer password: the old form is a replay
    owner_client.post(verified_url(user, "grant"), {"reason": "x", "issued": token})
    assert not flag(user)


def test_html_has_no_inline_script_or_style(owner_client):
    user = make_customer()
    reauth(owner_client)
    for url in (reverse("portal:customers"), detail_url(user), verified_url(user, "grant")):
        html = owner_client.get(url).content.decode()
        assert " style=" not in html and "<script>" not in html and "hx-on" not in html


def _incomplete_verified():
    from apps.accounts.actors import SYSTEM
    from apps.accounts.services import grant_verified

    user = make_customer(registered=False)
    CustomerProfile.objects.update_or_create(user=user, defaults={})
    grant_verified(user, "owner", actor=SYSTEM)
    return user


def test_incomplete_verified_badge_in_list_and_detail(owner_client):
    user = _incomplete_verified()
    full = make_customer(verified=True)
    url = reverse("portal:customers")
    html = owner_client.get(url, {"level": "verified"}).content.decode()
    assert user.email in html and html.count("Verified (profile incomplete)") == 1
    assert "verified-incomplete" in html and full.email in html
    detail = owner_client.get(detail_url(user)).content.decode()
    assert "Verified (profile incomplete)" in detail
    assert (
        "Verified (profile incomplete)" not in owner_client.get(detail_url(full)).content.decode()
    )


def test_grant_page_warns_when_the_profile_is_incomplete(owner_client):
    reauth(owner_client)
    warning = "The profile is incomplete: the customer cannot pay later"
    bare = make_customer(registered=False)
    assert warning in owner_client.get(verified_url(bare, "grant")).content.decode()
    ok = make_customer()
    assert warning not in owner_client.get(verified_url(ok, "grant")).content.decode()


def test_search_partial_carries_q_in_the_chips_and_the_count(owner_client):
    make_customer()
    user = make_customer()
    url = reverse("portal:customers")
    html = owner_client.get(url, {"q": user.email, "level": "registered"}, HTTP_HX_REQUEST="true")
    body = html.content.decode()
    assert "<html" not in body and 'hx-swap-oob="true"' in body and 'id="c-count"' in body
    assert f"q={user.email.replace('@', '%40')}" in body
    assert 'class="p-chips' in body
    full = owner_client.get(url, {"q": user.email}).content.decode()
    assert full.count('id="c-count"') == 1 and "hx-swap-oob" not in full


def test_a_multi_line_reason_is_accepted_and_kept_on_a_422(owner_client):
    user = make_customer()
    reauth(owner_client)
    token = issued(owner_client, user, "grant")
    long = "line one\r\n" * 30  # 300 characters with the line breaks
    ok = owner_client.post(verified_url(user, "grant"), {"reason": long, "issued": token})
    assert ok.status_code == 303 and flag(user)
    assert len(ActivityLog.objects.get(action="customer.verified_granted").data["reason"]) <= 200


def test_the_posted_reason_survives_a_422(owner_client, monkeypatch):
    from apps.orders.errors import ValidationFailed
    from apps.orders.services import verified

    user = make_customer()
    reauth(owner_client)
    token = issued(owner_client, user, "grant")

    def boom(*args, **kwargs):
        raise ValidationFailed(errors={"reason": []})

    monkeypatch.setattr(verified, "owner_grant_verified", boom)
    response = owner_client.post(
        verified_url(user, "grant"), {"reason": "keep this\r\nplease", "issued": token}
    )
    assert response.status_code == 422 and "keep this" in response.content.decode()


def test_staff_do_not_see_who_changed_verified(owner, owner_client, staff_client):
    from apps.orders.services.verified import owner_grant_verified

    user = make_customer()
    owner_grant_verified(user.pk, actor=owner, reason="why")
    assert owner.full_name in owner_client.get(detail_url(user)).content.decode()
    assert owner.full_name not in staff_client.get(detail_url(user)).content.decode()


def test_nul_in_the_search_is_harmless(owner_client):
    assert owner_client.get(reverse("portal:customers"), {"q": "\x00"}).status_code == 200
    assert owner_client.get(reverse("portal:customers"), {"q": "a\x00b"}).status_code == 200
