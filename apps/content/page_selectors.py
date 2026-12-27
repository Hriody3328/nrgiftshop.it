"""Reads for the content pages (plan-009 slice B).

The live pick is the SQL of `page_rules.pick_live`: per page the non-withdrawn version with
`effective_from <= now` and the latest start, then the higher number.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.db.models import Q, QuerySet

from .errors import PageNotFound
from .legal import LegalCodes, builtin_codes
from .page_models import Page, PageImage, PageKind, PageVersion, SystemKey

MAX_SEARCH = 80


def _live(now: datetime) -> QuerySet[PageVersion]:
    """`DISTINCT ON (page_id)`: the version in force per page."""
    return (
        PageVersion.objects.filter(withdrawn_at__isnull=True, effective_from__lte=now)
        .order_by("page_id", "-effective_from", "-number")
        .distinct("page_id")
    )


def _codes(found: dict[str, str]) -> LegalCodes:
    builtin = builtin_codes()
    return LegalCodes(
        terms=found.get(SystemKey.TERMS, builtin.terms),
        privacy=found.get(SystemKey.PRIVACY, builtin.privacy),
    )


def live_codes(now: datetime) -> LegalCodes:
    """The terms and privacy codes in force (1 query); built-in = `LEGAL_VERSION`."""
    rows = (
        _live(now)
        .filter(page__kind=PageKind.SYSTEM, page__key__in=(SystemKey.TERMS, SystemKey.PRIVACY))
        .values_list("page__key", "code")
    )
    return _codes(dict(rows))


def contact_privacy_code_at(when: datetime) -> str:
    """The privacy text the contact form showed at `when` (1 query). Versions are immutable and
    never back-dated, so the pick at a past time is reproducible.

    For the contact form only: its built-in notice has its own code (`CONTACT_PRIVACY_VERSION`),
    while checkout and accounts fall back to `LEGAL_VERSION` (`live_codes`)."""
    code = (
        _live(when)
        .filter(page__kind=PageKind.SYSTEM, page__key=SystemKey.PRIVACY)
        .values_list("code", flat=True)
        .first()
    )
    return code or str(settings.CONTACT_PRIVACY_VERSION)


def _live_one(now: datetime, **page_filter: str) -> PageVersion | None:
    return (
        PageVersion.objects.filter(
            withdrawn_at__isnull=True, effective_from__lte=now, **page_filter
        )
        .select_related("page", "lead_image")
        .order_by("-effective_from", "-number")
        .first()
    )


def live_system_page(key: str, now: datetime) -> PageVersion | None:
    return _live_one(now, page__kind=PageKind.SYSTEM, page__key=key)


def live_custom_page(slug: str, now: datetime) -> PageVersion | None:
    return _live_one(now, page__kind=PageKind.CUSTOM, page__slug=slug.replace("\x00", ""))


@dataclass(frozen=True)
class LinkRow:
    """One live page that can be linked."""

    page_id: int
    kind: str
    key: str
    slug: str
    in_footer: bool
    title_it: str
    title_en: str


@dataclass(frozen=True)
class LiveLinks:
    rows: tuple[LinkRow, ...]
    codes: LegalCodes


def page_links(now: datetime) -> LiveLinks:
    """What the shell links (1 query, no bodies): the live system pages, the live custom pages
    of the footer, and the legal codes."""
    found = (
        _live(now)
        .filter(Q(page__kind=PageKind.SYSTEM) | Q(page__in_footer=True))
        .values_list(
            "page_id",
            "page__kind",
            "page__key",
            "page__slug",
            "page__in_footer",
            "title_it",
            "title_en",
            "code",
        )
    )
    rows: list[LinkRow] = []
    codes: dict[str, str] = {}
    for page_id, kind, key, slug, in_footer, title_it, title_en, code in found:
        row = LinkRow(page_id, kind, key, slug, in_footer, title_it, title_en)
        rows.append(row)
        if row.kind == PageKind.SYSTEM:
            codes[row.key] = code
    return LiveLinks(rows=tuple(rows), codes=_codes(codes))


# --- portal -----------------------------------------------------------------------------------
def system_pages() -> list[Page]:
    """The system pages in the fixed order (1 query). A missing row is left out: treat it as an
    empty page."""
    order = {key: i for i, key in enumerate(SystemKey.values)}
    rows = Page.objects.filter(kind=PageKind.SYSTEM)
    return sorted(rows, key=lambda p: order[p.key])


def custom_pages(q: str = "") -> QuerySet[Page]:
    """The owner's pages, last changed first; `q` matches titles and the address."""
    qs = Page.objects.filter(kind=PageKind.CUSTOM)
    q = q.replace("\x00", "").strip()[:MAX_SEARCH]
    if q:
        qs = qs.filter(Q(title_it__icontains=q) | Q(title_en__icontains=q) | Q(slug__icontains=q))
    return qs.order_by("-updated_at", "-id")


def version_summary(
    page_ids: Collection[int], now: datetime
) -> dict[int, tuple[PageVersion | None, PageVersion | None]]:
    """{page_id: (live, next scheduled)} in 2 queries; every id asked for is a key."""
    ids = list(page_ids)
    live = {v.page_id: v for v in _live(now).filter(page_id__in=ids)}
    scheduled = {
        v.page_id: v
        for v in PageVersion.objects.filter(
            page_id__in=ids, withdrawn_at__isnull=True, effective_from__gt=now
        )
        .order_by("page_id", "effective_from", "number")
        .distinct("page_id")
    }
    return {i: (live.get(i), scheduled.get(i)) for i in ids}


def get_page(page_id: int) -> Page:
    try:
        return Page.objects.select_related("lead_image").get(pk=page_id)
    except Page.DoesNotExist:
        raise PageNotFound() from None


def versions_of(page_id: int) -> QuerySet[PageVersion]:
    """History: newest number first."""
    return (
        PageVersion.objects.filter(page_id=page_id)
        .select_related("published_by")
        .order_by("-number")
    )


def get_version(page_id: int, number: int) -> PageVersion:
    try:
        return PageVersion.objects.select_related("page", "lead_image", "published_by").get(
            page_id=page_id, number=number
        )
    except PageVersion.DoesNotExist:
        raise PageNotFound("This version does not exist.") from None


def images_by_url(urls: Collection[str]) -> dict[str, PageImage]:
    """The known images among these body URLs (no query when empty)."""
    prefix = str(settings.MEDIA_URL)
    names = {u.removeprefix(prefix) for u in urls if u.startswith(prefix)}
    if not names:
        return {}
    return {img.file.url: img for img in PageImage.objects.filter(file__in=names)}
