# ruff: noqa: F401  (fixtures imported from the contact tests)
"""plan-009 slice B (WP-L): the privacy code stored with a contact message, and the FAQ link."""

import time

import pytest
from django.conf import settings
from django.test import Client

from apps.content.models import ContactMessage
from apps.content.page_models import SystemKey
from apps.content.tests.page_helpers import system_page, version_row
from apps.storefront.forms_contact import make_token, token_issued_at
from apps.storefront.tests.test_contact_views import _clean, payload, url
from apps.storefront.views.contact import _shown_privacy_code

pytestmark = pytest.mark.django_db


def stored(**over) -> str:
    r = Client().post(url(), payload(**over))
    assert r.status_code == 302
    return ContactMessage.objects.get().privacy_version


def test_built_in_text_stores_the_contact_code():
    assert stored() == settings.CONTACT_PRIVACY_VERSION


def test_the_code_of_the_render_time_is_stored():
    page = system_page(SystemKey.PRIVACY)
    version_row(page, 1, hours=-3)
    version_row(page, 2, hours=-1)
    assert stored(ts=make_token(time.time() - 5400)) == "privacy-v1"


def test_a_new_render_stores_the_live_version():
    version_row(system_page(SystemKey.PRIVACY), 1, hours=-1)
    assert stored() == "privacy-v1"


def test_a_posted_code_is_ignored():
    assert stored(privacy_version="privacy-v9") == settings.CONTACT_PRIVACY_VERSION


@pytest.mark.parametrize("token", ["", "1700000000:forged"])
def test_a_missing_or_forged_token_means_the_live_code(token):
    assert token_issued_at(token) is None
    assert _shown_privacy_code(token) == settings.CONTACT_PRIVACY_VERSION
    version_row(system_page(SystemKey.PRIVACY), 1, hours=-1)
    assert _shown_privacy_code(token) == "privacy-v1"


def test_the_faq_link_shows_only_when_the_faq_is_live():
    text = "frequently asked questions</a>"
    assert text not in Client().get(url("en")).content.decode()
    version_row(system_page(SystemKey.FAQ), 1, hours=-1)
    assert text in Client().get(url("en")).content.decode()
