from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from apps.content import page_rules, page_selectors
from apps.content.errors import PageNotFound
from apps.content.legal import LegalCodes
from apps.content.page_models import Page, PageVersion

from .page_helpers import ensure_system_pages, image_row, system_page, version_row

pytestmark = pytest.mark.django_db


def _custom(slug, **over):
    return Page.objects.create(kind="custom", slug=slug, **over)


def test_live_codes_is_one_query_with_the_builtin_fallback(django_assert_num_queries, settings):
    settings.LEGAL_VERSION = "legal-x"
    with django_assert_num_queries(1):
        assert page_selectors.live_codes(timezone.now()) == LegalCodes("legal-x", "legal-x")
    terms = system_page("terms")
    version_row(terms, 1, hours=-5)
    version_row(terms, 2, hours=-1)
    version_row(terms, 3, hours=5)
    version_row(system_page("cookie"), 1)
    with django_assert_num_queries(1):
        codes = page_selectors.live_codes(timezone.now())
    assert codes == LegalCodes("terms-v2", "legal-x")


def test_contact_privacy_code_at_a_past_time(settings, django_assert_num_queries):
    now = timezone.now()
    privacy = system_page("privacy")
    version_row(privacy, 1, hours=-5)
    version_row(privacy, 2, hours=-1)
    version_row(privacy, 3, hours=5, withdrawn_at=now)
    with django_assert_num_queries(1):
        assert page_selectors.contact_privacy_code_at(now) == "privacy-v2"
    assert page_selectors.contact_privacy_code_at(now - timedelta(hours=2)) == "privacy-v1"
    assert page_selectors.contact_privacy_code_at(now - timedelta(days=2)) == (
        settings.CONTACT_PRIVACY_VERSION
    )
    assert page_selectors.contact_privacy_code_at(now + timedelta(hours=9)) == "privacy-v2"


def test_the_sql_pick_matches_the_rule():
    now = timezone.now()
    terms, about = system_page("terms"), system_page("about")
    # The same start: only the number decides. The index already yields number order, so it is
    # switched off (until the test's rollback): the SQL itself has to break the tie.
    with connection.cursor() as cur:
        cur.execute("SET LOCAL enable_indexscan = off")
        cur.execute("SET LOCAL enable_bitmapscan = off")
    version_row(terms, 1, effective_from=now - timedelta(hours=2))
    version_row(terms, 2, effective_from=now - timedelta(hours=2))
    version_row(terms, 3, hours=-9)
    version_row(terms, 4, hours=4)
    version_row(about, 1, hours=-1)
    version_row(about, 2, hours=3, withdrawn_at=now)
    expected = page_rules.pick_live(PageVersion.objects.all(), now)
    summary = page_selectors.version_summary([terms.pk, about.pk], now)
    assert {pk: live for pk, (live, _next) in summary.items()} == expected
    assert expected[terms.pk].number == 2
    assert page_selectors.live_system_page("terms", now).number == 2
    assert page_selectors.live_codes(now).terms == "terms-v2"


def test_live_page_reads_are_one_query(django_assert_num_queries):
    now = timezone.now()
    about = system_page("about")
    version_row(about, 1, lead_image=image_row())
    page = _custom("news")
    version_row(page, 1)
    with django_assert_num_queries(1):
        found = page_selectors.live_system_page("about", now)
        assert found.page.key == "about" and found.lead_image.width == 800
    with django_assert_num_queries(1):
        assert page_selectors.live_custom_page("news", now).page == page
    assert page_selectors.live_custom_page("nope\x00", now) is None
    assert page_selectors.live_system_page("terms", now) is None


def test_page_links_is_one_query(django_assert_num_queries, settings):
    now = timezone.now()
    version_row(system_page("terms"), 1)
    version_row(system_page("faq"), 1)
    shown, hidden = _custom("shown", in_footer=True), _custom("hidden")
    version_row(shown, 1)
    version_row(hidden, 1)
    version_row(_custom("later", in_footer=True), 1, hours=3)
    with django_assert_num_queries(1) as ctx:
        live = page_selectors.page_links(now)
    assert "body_it" not in ctx.captured_queries[0]["sql"]
    assert sorted(r.key or r.slug for r in live.rows) == ["faq", "shown", "terms"]
    assert live.codes == LegalCodes("terms-v1", settings.LEGAL_VERSION)


def test_system_pages_keep_the_order_and_skip_missing_rows(django_assert_num_queries):
    ensure_system_pages()
    with django_assert_num_queries(1):
        assert [p.key for p in page_selectors.system_pages()] == list(page_rules.SYSTEM_PAGES)


def test_custom_pages_search_and_order():
    old = _custom("old-news", title_it="Vecchio", updated_at=timezone.now() - timedelta(days=1))
    new = _custom("sale", title_en="Summer News")
    assert list(page_selectors.custom_pages()) == [new, old]
    assert list(page_selectors.custom_pages("news\x00")) == [new, old]
    assert list(page_selectors.custom_pages("vecc")) == [old]


def test_version_summary_is_two_queries(django_assert_num_queries):
    page, empty = system_page("terms"), system_page("faq")
    live = version_row(page, 1)
    next_one = version_row(page, 3, hours=2)
    version_row(page, 2, hours=9)
    with django_assert_num_queries(2):
        summary = page_selectors.version_summary([page.pk, empty.pk], timezone.now())
    assert summary == {page.pk: (live, next_one), empty.pk: (None, None)}


def test_portal_getters():
    page = system_page("terms")
    first, second = version_row(page, 1), version_row(page, 2)
    assert page_selectors.get_page(page.pk) == page
    assert list(page_selectors.versions_of(page.pk)) == [second, first]
    assert page_selectors.get_version(page.pk, 1) == first
    with pytest.raises(PageNotFound):
        page_selectors.get_page(0)
    with pytest.raises(PageNotFound):
        page_selectors.get_version(page.pk, 7)


def test_images_by_url(django_assert_num_queries):
    image = image_row()
    with django_assert_num_queries(0):
        assert page_selectors.images_by_url([]) == {}
        assert page_selectors.images_by_url(["https://example.test/a.webp"]) == {}
    found = page_selectors.images_by_url([image.file.url, "/media/pages/nope.webp"])
    assert found == {image.file.url: image}
