"""Banner rows in the owner's Activity log (plan-009 AC11): labels, the name and the link."""

# ruff: noqa: F403

import pytest

from apps.audit.models import ActivityLog
from apps.content.services.banners import delete_banner, duplicate_banner
from apps.content.tests.banner_helpers import make_banner
from apps.portal.activity.labels import action_label, object_refs

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
URL = "/portal/activity-log/"
ACTIONS = ("created", "updated", "published", "ended", "unpublished", "duplicated", "deleted")


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path), "base_url": "/media/"},
        },
    }


@pytest.mark.parametrize("action", ACTIONS)
def test_labels(action):
    label = action_label(ActivityLog(action=f"content.banner.{action}"))
    assert label.startswith("Banner ")


def test_name_and_link(owner_client, owner):
    banner = make_banner(owner, name="Natale 2026")
    html = owner_client.get(URL).content.decode()
    assert "Banner created" in html
    assert f'href="/portal/banners/{banner.pk}/"' in html and ">Natale 2026</a>" in html


def test_deleted_banner_has_no_link(owner_client, owner):
    banner = make_banner(owner, name="Gone")
    number = banner.pk
    delete_banner(number, actor=owner)
    html = owner_client.get(URL).content.decode()
    assert f"Banner #{number}" in html and f'href="/portal/banners/{number}/"' not in html


def test_one_query_for_all_banner_names(owner, django_assert_num_queries):
    first = make_banner(owner)
    duplicate_banner(first.pk, actor=owner)
    rows = list(ActivityLog.objects.filter(object_type="content.banner"))
    with django_assert_num_queries(1):
        refs = object_refs(rows, {})
    assert len(refs) == len(rows) == 2
