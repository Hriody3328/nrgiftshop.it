import pytest
from django.utils import timezone

from apps.content import selectors
from apps.content.banner_rules import pick_live
from apps.content.errors import BannerNotFound
from apps.content.models import Banner

from .banner_helpers import row

pytestmark = pytest.mark.django_db


def test_live_banners_is_one_query_and_matches_the_rule(django_assert_num_queries):
    now = timezone.now()
    row(starts=-3, now=now)
    row(starts=-1, ends=1, now=now)
    winner = row(starts=-1, now=now)  # same start: the higher id
    promo = row("promo_a", starts=-5, now=now)
    row("promo_b", starts=1, now=now)
    row("promo_b", starts=-2, ends=-1, now=now)
    row("promo_b", status="draft", now=now)
    with django_assert_num_queries(1):
        live = selectors.live_banners(now)
    assert live == {"hero": winner, "promo_a": promo}
    assert live == pick_live(Banner.objects.all(), now)


def test_list_and_counts(django_assert_num_queries):
    now = timezone.now()
    waiting = row(starts=-3, name="Natale vecchio", now=now)
    live = row(starts=-1, name="Natale", now=now)
    scheduled = row(starts=1, name="Pasqua", now=now)
    ended = row("promo_a", starts=-2, ends=-1, name="Saldi", now=now)
    draft = row("promo_a", status="draft", ends=-1, starts=-2, name="Bozza", now=now)

    def ids(q="", status="", slot=""):
        return {b.pk for b in selectors.banner_list(q, status, slot, now)}

    assert ids() == ids(status="bogus") == {b.pk for b in (waiting, live, scheduled, ended, draft)}
    with django_assert_num_queries(1):
        assert ids(status="live") == {live.pk}
    assert ids(status="scheduled") == {scheduled.pk}
    assert ids(status="ended") == {ended.pk}
    assert ids(status="draft") == {draft.pk}
    assert ids(q=" natale ") == {waiting.pk, live.pk}
    assert ids(slot="promo_a", status="ended") == {ended.pk}
    assert ids(q="Saldi", status="live") == set()

    with django_assert_num_queries(1):
        counts = selectors.banner_counts("", "", now, [live.pk])
    assert counts == {"all": 5, "live": 1, "scheduled": 1, "draft": 1, "ended": 1}
    assert selectors.banner_counts("natale", "", now, [live.pk])["all"] == 2
    assert selectors.banner_counts("", "promo_a", now, [])["live"] == 0


def test_get_banner():
    b = row()
    assert selectors.get_banner(b.pk) == b
    with pytest.raises(BannerNotFound):
        selectors.get_banner(b.pk + 1)
