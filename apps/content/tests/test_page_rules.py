from datetime import timedelta

import pytest
from django.utils import timezone

from apps.content import page_rules as rules
from apps.content.page_models import Page, PageVersion, SystemKey

NOW = timezone.now()


def _v(pk, number, hours, *, page=1, withdrawn=False):
    return PageVersion(
        pk=pk,
        page_id=page,
        number=number,
        effective_from=NOW + timedelta(hours=hours),
        withdrawn_at=NOW - timedelta(days=9) if withdrawn else None,
    )


def test_system_pages_follow_the_fixed_order_and_flags():
    assert list(rules.SYSTEM_PAGES) == SystemKey.values
    specs = rules.SYSTEM_PAGES.values()
    assert {s.key for s in specs if s.legal} == {"privacy", "cookie", "terms", "returns"}
    assert {s.key for s in specs if s.stamped} == {"privacy", "terms"}
    assert {s.key for s in specs if s.builtin_template} == {"privacy", "terms", "about"}


def test_pick_live_table():
    scheduled = _v(1, 5, 3)
    withdrawn = _v(2, 4, -1, withdrawn=True)
    tie_low, tie_high = _v(3, 1, -2), _v(4, 2, -2)
    older = _v(5, 3, -9)  # a higher number with an earlier start does not win
    other = _v(6, 1, 0, page=2)  # effective exactly now
    live = rules.pick_live([scheduled, withdrawn, tie_high, tie_low, older, other], NOW)
    assert live == {1: tie_high, 2: other}
    assert rules.pick_live([scheduled], NOW) == {}


def test_version_status():
    assert rules.version_status(_v(1, 1, -1, withdrawn=True), 1, NOW) == "withdrawn"
    assert rules.version_status(_v(1, 1, 1), None, NOW) == "scheduled"
    assert rules.version_status(_v(1, 1, -1), 1, NOW) == "live"
    assert rules.version_status(_v(1, 1, -1), 2, NOW) == "past"


def test_effective_from():
    later = NOW + timedelta(days=365)
    assert rules.effective_from(None, NOW) == NOW
    assert rules.effective_from(NOW - timedelta(days=1), NOW) == NOW
    assert rules.effective_from(later, NOW) == later
    with pytest.raises(ValueError):
        rules.effective_from(later + timedelta(seconds=1), NOW)


def test_clean_slug():
    assert rules.clean_slug(" News-2026 ") == "news-2026"
    for bad in ("", "a b", "a--b", "-a", "a-", "è", "a" * 61, "a/b"):
        with pytest.raises(ValueError):
            rules.clean_slug(bad)


def test_codes_fit_twenty_characters():
    for key in SystemKey.values:
        assert len(rules.code_for(Page(kind="system", key=key), 99999)) <= 20
    assert rules.code_for(Page(pk=42, kind="custom"), 3) == "p42-v3"
    assert rules.code_for(Page(kind="system", key="terms"), 1) == "terms-v1"


def test_digest_is_stable_and_empty_for_nothing():
    assert rules.digest(rules.PageContent()) == ""
    content = rules.PageContent(title_it="A", faq=(rules.FaqItem(q_it="?"),))
    assert rules.digest(content) == rules.digest(
        rules.PageContent(title_it="A", faq=(rules.FaqItem(q_it="?"),))
    )
    assert len(rules.digest(content)) == 64
    assert rules.digest(content) != rules.digest(rules.PageContent(title_it="B"))
    image = rules.LeadImage("/media/x", 1, 1)
    assert rules.digest(rules.PageContent(lead_image=image, title_it="B")) == rules.digest(
        rules.PageContent(title_it="B")
    )


def test_missing_for_publish_per_shape():
    empty = rules.PageContent()
    plain = Page(kind="system", key="shipping")
    assert set(rules.missing_for_publish(plain, empty)) == {"title_it", "body_it"}
    ok = rules.PageContent(title_it="T", body_it="<p>x</p>")
    assert rules.missing_for_publish(plain, ok) == {}
    faq = Page(kind="system", key="faq")
    half = rules.PageContent(title_it="T", body_it="<p>x</p>", faq=(rules.FaqItem(q_it="?"),))
    assert set(rules.missing_for_publish(faq, half)) == {"faq"}
    full = rules.PageContent(title_it="T", faq=(rules.FaqItem(q_it="?", a_it="<p>sì</p>"),))
    assert rules.missing_for_publish(faq, full) == {}
    assert set(rules.missing_for_publish(Page(kind="custom", slug=""), ok)) == {"slug"}


def test_draft_marker():
    assert rules.has_draft_marker("<p>DRAFT \u2013 check</p>")
    assert rules.has_draft_marker("<p>BOZZA - controlla</p>")
    assert not rules.has_draft_marker("<p>A draft of the menu</p>")


def test_display_table():
    live, scheduled = _v(1, 3, -1), _v(2, 4, 5)
    terms = Page(kind="system", key="terms")
    assert rules.display(terms, live, scheduled).label == "Live v3"
    assert rules.display(terms, None, scheduled).label == "Scheduled v4"
    assert rules.display(terms, None, None).label == "Built-in"
    assert not rules.display(terms, None, None).draft_changes
    # a draft over the built-in text is not live yet: the chip says so
    assert rules.display(
        Page(kind="system", key="terms", draft_digest="a"), None, None
    ).draft_changes
    shipping = Page(kind="system", key="shipping")
    assert rules.display(shipping, None, None).label == "Empty"
    assert not rules.display(shipping, None, None).draft_changes
    drafted = Page(kind="system", key="shipping", draft_digest="a")
    assert rules.display(drafted, None, None).pill == "draft"
    assert not rules.display(drafted, None, None).draft_changes  # nothing published yet
    published = Page(kind="system", key="terms", draft_digest="a", published_digest="a")
    status = rules.display(published, live, scheduled)
    assert (status.draft_changes, status.legal) == (False, True)
    assert (status.live_number, status.scheduled_number) == (3, 4)
    published.draft_digest = "b"
    assert rules.display(published, live, None).draft_changes
