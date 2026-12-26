"""Reads for the content app."""

from collections.abc import Collection
from datetime import datetime

from django.db.models import Count, Q, QuerySet

from apps.accounts.models import Role, User

from .banner_models import Banner, BannerStatus
from .banner_rules import in_window_q
from .errors import BannerNotFound

MAX_SEARCH = 80


def active_owners() -> list[User]:
    """Active owners: they get the contact email when the shop email is blank."""
    return list(User.objects.filter(role=Role.OWNER, is_active=True).order_by("id"))


def _winners(now: datetime) -> QuerySet[Banner]:
    """`DISTINCT ON (slot)`: per slot the latest start, then the higher id."""
    return (
        Banner.objects.filter(in_window_q(now))
        .order_by("slot", "-starts_at", "-id")
        .distinct("slot")
    )


def live_banners(now: datetime) -> dict[str, Banner]:
    """The banner on the home page now, per slot (1 query). A slot without one is absent."""
    return {b.slot: b for b in _winners(now)}


def _matching(q: str, slot: str) -> QuerySet[Banner]:
    qs = Banner.objects.all()
    q = q.replace("\x00", "").strip()[:MAX_SEARCH]
    if q:
        qs = qs.filter(name__icontains=q)
    if slot:
        qs = qs.filter(slot=slot)
    return qs


def _tab_filters(now: datetime, live_ids: Collection[int] | QuerySet) -> dict[str, Q]:
    published = Q(status=BannerStatus.PUBLISHED)
    return {
        "live": Q(pk__in=live_ids),
        "scheduled": published & Q(starts_at__gt=now),
        "draft": Q(status=BannerStatus.DRAFT),
        "ended": published & Q(ends_at__lte=now),
    }


def banner_list(q: str, status: str, slot: str, now: datetime) -> QuerySet[Banner]:
    """`status` = live | scheduled | draft | ended; anything else = all (waiting ones included).
    Last changed first."""
    qs = _matching(q, slot)
    wanted = _tab_filters(now, _winners(now).values("pk")).get(status)
    if wanted is not None:
        qs = qs.filter(wanted)
    return qs.order_by("-updated_at", "-id")


def banner_counts(q: str, slot: str, now: datetime, live_ids: Collection[int]) -> dict[str, int]:
    """{"all", "live", "scheduled", "draft", "ended"} under the same search (1 aggregate)."""
    tabs = _tab_filters(now, list(live_ids))
    return _matching(q, slot).aggregate(
        all=Count("pk"), **{key: Count("pk", filter=cond) for key, cond in tabs.items()}
    )


def get_banner(banner_id: int) -> Banner:
    try:
        return Banner.objects.get(pk=banner_id)
    except Banner.DoesNotExist:
        raise BannerNotFound() from None
