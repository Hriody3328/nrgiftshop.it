"""Page rows in the owner's Activity log (plan-009 AC17): labels, the name and the link."""

# ruff: noqa: F403

import pytest

from apps.audit.models import ActivityLog
from apps.content.services.pages import delete_custom_page
from apps.content.tests.page_helpers import draft, ensure_system_pages, make_custom, system_page
from apps.portal.activity.labels import action_label, object_refs

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
URL = "/portal/activity-log/"
ACTIONS = (
    "created", "updated", "starter_loaded", "published", "withdrawn", "restored", "deleted",
)  # fmt: skip


@pytest.mark.parametrize("action", ACTIONS)
def test_labels(action):
    label = action_label(ActivityLog(action=f"content.page.{action}"))
    assert label.startswith("Page ")


def test_name_and_link(owner_client, owner):
    page = make_custom(owner, title_it="Natale 2026")
    html = owner_client.get(URL).content.decode()
    assert "Page created" in html
    assert f'href="/portal/pages/{page.pk}/"' in html and ">Natale 2026</a>" in html


def test_shop_page_shows_its_label(owner_client, owner):
    ensure_system_pages()
    page = draft(owner, system_page("terms"))
    html = owner_client.get(URL).content.decode()
    assert f'href="/portal/pages/{page.pk}/"' in html and ">Terms of sale</a>" in html


def test_deleted_page_has_no_link(owner_client, owner):
    page = make_custom(owner)
    number = page.pk
    delete_custom_page(number, actor=owner)
    html = owner_client.get(URL).content.decode()
    assert f"Page #{number}" in html and f'href="/portal/pages/{number}/"' not in html


def test_one_query_for_all_page_names(owner, django_assert_num_queries):
    make_custom(owner, "one")
    make_custom(owner, "two")
    rows = list(ActivityLog.objects.filter(object_type="content.page"))
    with django_assert_num_queries(1):
        refs = object_refs(rows, {})
    assert len(refs) == len(rows) == 2
