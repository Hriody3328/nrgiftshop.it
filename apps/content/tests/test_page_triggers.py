from datetime import timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.content.page_models import Page, PageVersion

from .page_helpers import system_page, version_row

pytestmark = pytest.mark.django_db


def _refused(queryset, **change):
    with pytest.raises(IntegrityError), transaction.atomic():
        queryset.update(**change)


def _sql(statement: str, pk: int) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, [pk])


@pytest.mark.parametrize(
    "change",
    [
        {"body_it": "<p>altro</p>"},
        {"code": "terms-v9"},
        {"title_it": "Altro"},
        {"effective_from": timezone.now()},
        {"image_ids": [1]},
    ],
)
def test_a_version_is_frozen(change):
    version = version_row(system_page("terms"))
    _refused(PageVersion.objects.filter(pk=version.pk), **change)


def test_withdrawn_at_is_set_once():
    version = version_row(system_page("terms"), hours=5)
    rows = PageVersion.objects.filter(pk=version.pk)
    assert rows.update(withdrawn_at=timezone.now()) == 1
    _refused(rows, withdrawn_at=timezone.now() + timedelta(seconds=1))
    _refused(rows, withdrawn_at=None)


def test_a_system_page_and_its_versions_are_never_deleted():
    page = system_page("terms")
    with pytest.raises(IntegrityError), transaction.atomic():
        _sql("DELETE FROM content_page WHERE id = %s", page.pk)
    version = version_row(page)
    with pytest.raises(IntegrityError), transaction.atomic():
        PageVersion.objects.filter(pk=version.pk).delete()


def test_a_custom_page_and_its_versions_are_deleted():
    page = Page.objects.create(kind="custom", slug="news")
    version_row(page)
    _sql("DELETE FROM content_pageversion WHERE page_id = %s", page.pk)
    assert not PageVersion.objects.filter(page=page).exists()  # the trigger did not skip it
    _sql("DELETE FROM content_page WHERE id = %s", page.pk)
    assert not Page.objects.filter(pk=page.pk).exists()


def test_kind_and_key_of_a_page_are_frozen():
    rows = Page.objects.filter(pk=system_page("shipping").pk)
    _refused(rows, key="faq")
    _refused(rows, kind="custom", key="", slug="x")
    assert rows.update(title_it="Spedizioni") == 1
