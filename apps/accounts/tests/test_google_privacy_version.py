"""plan-009 slice B (WP-L): the privacy code stored with account consents."""

import time
from datetime import timedelta

import pytest
from django.apps import apps
from django.conf import settings
from django.test import Client
from django.utils import timezone

from apps.accounts import customer_services
from apps.accounts.legal_hooks import PRIVACY_SHOWN_KEY
from apps.accounts.models import ConsentRecord
from apps.accounts.privacy_services import erase_customer

from .test_google_adapter import make_request, payload, run_google, shop

pytestmark = pytest.mark.django_db


def publish_privacy(number: int = 1) -> None:
    """A live privacy version, built through the app registry: accounts imports no content."""
    page, _ = apps.get_model("content", "Page").objects.get_or_create(kind="system", key="privacy")
    apps.get_model("content", "PageVersion").objects.create(
        page=page,
        number=number,
        code=f"privacy-v{number}",
        title_it="Privacy",
        body_it="<p>Testo</p>",
        digest=f"d{number}",
        effective_from=timezone.now() - timedelta(minutes=10 // number),
    )


def signup(shown: str | None = None, age: int = 0) -> ConsentRecord:
    request = make_request()
    if shown is not None:
        request.session[PRIVACY_SHOWN_KEY] = [shown, int(time.time()) - age]
    assert run_google(request, payload()).status_code == 302
    assert PRIVACY_SHOWN_KEY not in request.session  # used up
    return ConsentRecord.objects.get(kind="privacy_ack")


def test_the_login_page_puts_the_shown_code_in_the_session(settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True
    publish_privacy()
    client = Client()
    assert client.get(shop("login")).status_code == 200
    code, issued_at = client.session[PRIVACY_SHOWN_KEY]
    assert code == "privacy-v1" and 0 <= time.time() - issued_at < 60


def test_signup_stores_the_code_the_login_page_showed():
    publish_privacy(1)
    publish_privacy(2)
    assert signup("privacy-v1").version == "privacy-v1"


def test_signup_long_after_the_login_page_stores_the_live_code():
    publish_privacy(1)
    publish_privacy(2)
    assert signup("privacy-v1", age=31 * 60).version == "privacy-v2"


def test_signup_without_a_session_code_stores_the_live_one():
    publish_privacy()
    assert signup().version == "privacy-v1"


def test_signup_while_built_in_stores_the_built_in_code():
    assert signup().version == settings.LEGAL_VERSION


def test_newsletter_and_erasure_store_the_live_code(make_user):
    publish_privacy()
    user = make_user("c@example.test", "customer")
    assert customer_services.set_newsletter(user, True)
    erase_customer(user)
    rows = ConsentRecord.objects.filter(user=user).order_by("id")
    assert [(r.source, r.version) for r in rows] == [
        ("settings", "privacy-v1"),
        ("erasure", "privacy-v1"),
    ]
