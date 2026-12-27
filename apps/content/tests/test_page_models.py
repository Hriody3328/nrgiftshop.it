import pytest
from django.db import IntegrityError, transaction

from apps.content.page_models import Page, PageKind, SystemKey, page_image_path

from .page_helpers import ensure_system_pages, image_row, system_page, version_row

pytestmark = pytest.mark.django_db


def test_migration_seeds_the_eight_system_pages_empty():
    rows = Page.objects.filter(kind=PageKind.SYSTEM)
    assert sorted(rows.values_list("key", flat=True)) == sorted(SystemKey.values)
    assert rows.count() == 8
    assert not rows.exclude(draft_digest="", published_digest="", title_it="").exists()


def test_ensure_system_pages_is_idempotent():
    ensure_system_pages()
    ensure_system_pages()
    assert Page.objects.count() == 8


def test_image_path_is_random_and_drops_the_upload_name():
    first, second = page_image_path(None, "me.png"), page_image_path(None, "me.png")
    assert first != second
    assert first.startswith("pages/") and first.endswith(".webp")
    assert "me" not in first.removeprefix("pages/").removesuffix(".webp")


@pytest.mark.parametrize(
    "values",
    [
        {"kind": "other"},
        {"kind": "system", "key": "nope"},
        {"kind": "system", "key": "faq"},  # a second FAQ
        {"kind": "custom", "slug": ""},
        {"kind": "custom", "slug": "Bad Slug"},
        {"kind": "custom", "slug": "ok", "key": "faq"},
        {"kind": "custom", "slug": "ok", "faq": [{"q_it": "?"}]},
        {"kind": "custom", "slug": "ok", "faq": {}},
        {"kind": "custom", "slug": "ok", "body_it": "x" * 100_001},
    ],
)
def test_checks_refuse_bad_rows(values):
    with pytest.raises(IntegrityError), transaction.atomic():
        Page.objects.create(**values)


def test_only_about_has_a_lead_image_and_only_custom_is_in_the_footer():
    image = image_row()
    for key, change in (("terms", {"lead_image": image}), ("terms", {"in_footer": True})):
        with pytest.raises(IntegrityError), transaction.atomic():
            Page.objects.filter(pk=system_page(key).pk).update(**change)
    Page.objects.filter(pk=system_page("about").pk).update(lead_image=image)


def test_custom_slug_is_unique():
    Page.objects.create(kind="custom", slug="news")
    with pytest.raises(IntegrityError), transaction.atomic():
        Page.objects.create(kind="custom", slug="news")


@pytest.mark.parametrize(
    "over", [{"number": 0}, {"title_it": "  "}, {"faq": "x"}, {"body_en": "x" * 100_001}]
)
def test_version_checks(over):
    with pytest.raises(IntegrityError), transaction.atomic():
        version_row(system_page("terms"), **{"number": 1, **over})


def test_version_number_is_unique_per_page():
    page = system_page("terms")
    version_row(page, 1)
    with pytest.raises(IntegrityError), transaction.atomic():
        version_row(page, 1, code="terms-other")
