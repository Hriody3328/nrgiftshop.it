"""Pure page rules (plan-009 slice B): the system pages, the digest, codes, publish checks,
status and the live pick. No queries and no writes."""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from . import page_html
from .page_models import SLUG_REGEX, Page, PageKind, PageVersion, SystemKey

# --- system pages -----------------------------------------------------------------------------
LEGAL_SHAPE, PLAIN_SHAPE, FAQ_SHAPE, ABOUT_SHAPE = "legal", "plain", "faq", "about"


@dataclass(frozen=True)
class SystemSpec:
    key: str
    label: str  # portal
    shape: str  # legal | plain | faq | about
    builtin_template: str  # "" = 404 until a version is in force
    legal: bool  # version line, Seller box, "your legal responsibility"
    stamped: bool  # its code is stored with orders / consents
    url_name: str
    title_it: str  # starter titles
    title_en: str


def _spec(
    key: SystemKey,
    shape: str,
    url_name: str,
    title_it: str,
    title_en: str,
    *,
    builtin: str = "",
    legal: bool = False,
    stamped: bool = False,
) -> SystemSpec:
    return SystemSpec(
        key=key.value,
        label=str(key.label),
        shape=shape,
        builtin_template=builtin,
        legal=legal,
        stamped=stamped,
        url_name=f"storefront:{url_name}",
        title_it=title_it,
        title_en=title_en,
    )


SYSTEM_PAGES: dict[str, SystemSpec] = {
    s.key: s
    for s in (
        _spec(
            SystemKey.PRIVACY, LEGAL_SHAPE, "privacy", "Informativa sulla privacy",
            "Privacy policy", builtin="storefront/privacy.html", legal=True, stamped=True,
        ),
        _spec(
            SystemKey.COOKIE, LEGAL_SHAPE, "cookie_policy", "Informativa sui cookie",
            "Cookie policy", legal=True,
        ),
        _spec(
            SystemKey.TERMS, LEGAL_SHAPE, "terms", "Condizioni di vendita", "Terms of sale",
            builtin="storefront/terms.html", legal=True, stamped=True,
        ),
        _spec(
            SystemKey.RETURNS, LEGAL_SHAPE, "returns_policy", "Resi e rimborsi",
            "Returns and refunds", legal=True,
        ),
        _spec(SystemKey.SHIPPING, PLAIN_SHAPE, "shipping_info", "Spedizioni", "Shipping"),
        _spec(
            SystemKey.FAQ, FAQ_SHAPE, "faq", "Domande frequenti", "Frequently asked questions",
        ),
        _spec(
            SystemKey.ABOUT, ABOUT_SHAPE, "about", "Chi siamo", "About us",
            builtin="storefront/about.html",
        ),
        _spec(
            SystemKey.CORPORATE, PLAIN_SHAPE, "corporate_gifts", "Regali aziendali",
            "Corporate gifts",
        ),
    )
}  # fmt: skip


# --- content ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class FaqItem:
    q_it: str = ""
    q_en: str = ""
    a_it: str = ""
    a_en: str = ""


@dataclass(frozen=True)
class LeadImage:
    url: str
    width: int
    height: int


@dataclass(frozen=True)
class PageContent:
    """What a draft, a version and a preview hold."""

    title_it: str = ""
    title_en: str = ""
    meta_it: str = ""
    meta_en: str = ""
    body_it: str = ""
    body_en: str = ""
    faq: tuple[FaqItem, ...] = ()
    lead_image_id: int | None = None
    lead_image: LeadImage | None = None  # for rendering only; not part of the digest


def digest(content: PageContent) -> str:
    """ "" for an empty content, so a seeded page shows no "Draft changes"."""
    if content == PageContent():
        return ""
    data = asdict(content)
    del data["lead_image"]
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def code_for(page: Page, number: int) -> str:
    """The version code stored with orders and consents (at most 20 characters)."""
    prefix = page.key if page.kind == PageKind.SYSTEM else f"p{page.pk}"
    return f"{prefix}-v{number}"


# --- publish ----------------------------------------------------------------------------------
MAX_AHEAD = timedelta(days=365)
SLUG_MAX = 60
_SLUG = re.compile(SLUG_REGEX)


def effective_from(requested: datetime | None, now: datetime) -> datetime:
    """Empty or past = now. ValueError(message) more than a year ahead."""
    if requested is None or requested <= now:
        return now
    if requested - now > MAX_AHEAD:
        raise ValueError("Choose a date at most 365 days from now.")
    return requested


def clean_slug(raw: str) -> str:
    """Lowercase; ValueError(message) when it is not a usable address."""
    slug = (raw or "").strip().lower()
    if not slug:
        raise ValueError("Enter the address of the page.")
    if len(slug) > SLUG_MAX:
        raise ValueError(f"At most {SLUG_MAX} characters.")
    if not _SLUG.fullmatch(slug):
        raise ValueError("Use letters a-z, digits and single hyphens between them.")
    return slug


def missing_for_publish(page: Page, content: PageContent) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}
    if not content.title_it.strip():
        errors["title_it"] = ["Write the Italian title."]
    if page.key == SystemKey.FAQ:
        if not any(i.q_it.strip() and not page_html.is_empty(i.a_it) for i in content.faq):
            errors["faq"] = ["Add at least one question with an Italian question and answer."]
    elif page_html.is_empty(content.body_it):
        errors["body_it"] = ["Write the Italian text."]
    if page.kind == PageKind.CUSTOM:
        try:
            clean_slug(page.slug)
        except ValueError as exc:
            errors["slug"] = [str(exc)]
    return errors


_DRAFT_MARKER = re.compile(r"\b(DRAFT|BOZZA)\s*[-\u2013\u2014]")


def has_draft_marker(text: str) -> bool:
    """The starter's "check this with your lawyer" note is still in the text."""
    return bool(_DRAFT_MARKER.search(text or ""))


# --- status and live pick ---------------------------------------------------------------------
@dataclass(frozen=True)
class PageStatus:
    pill: str  # live | scheduled | builtin | draft | empty
    label: str  # "Live v3", "Scheduled v4", "Built-in", "Draft", "Empty"
    tone: str  # ok | warn | off
    live_number: int | None
    scheduled_number: int | None
    scheduled_from: datetime | None
    draft_changes: bool
    legal: bool


def display(page: Page, live: PageVersion | None, scheduled: PageVersion | None) -> PageStatus:
    """The list and editor pill. `scheduled` = the next version that is not in force yet."""
    spec = SYSTEM_PAGES.get(page.key)
    if live is not None:
        pill, label, tone = "live", f"Live v{live.number}", "ok"
    elif scheduled is not None:
        pill, label, tone = "scheduled", f"Scheduled v{scheduled.number}", "warn"
    elif spec is not None and spec.builtin_template:
        pill, label, tone = "builtin", "Built-in", "off"
    elif page.draft_digest:
        pill, label, tone = "draft", "Draft", "off"
    else:
        pill, label, tone = "empty", "Empty", "off"
    return PageStatus(
        pill=pill,
        label=label,
        tone=tone,
        live_number=live.number if live else None,
        scheduled_number=scheduled.number if scheduled else None,
        scheduled_from=scheduled.effective_from if scheduled else None,
        # a never-published page is just a draft: the chip compares with a published version,
        # or with the built-in text a legal page shows until its first publish
        draft_changes=page.draft_digest != page.published_digest
        and (bool(page.published_digest) or pill == "builtin"),
        legal=bool(spec and spec.legal),
    )


def version_status(version: PageVersion, live_id: int | None, now: datetime) -> str:
    """ "withdrawn" | "scheduled" | "live" | "past"."""
    if version.withdrawn_at is not None:
        return "withdrawn"
    if version.effective_from > now:
        return "scheduled"
    return "live" if version.pk == live_id else "past"


def pick_live(versions: Iterable[PageVersion], now: datetime) -> dict[int, PageVersion]:
    """Per page the non-withdrawn version in force with the latest start; on a tie the higher
    number. The selectors apply the same rule in SQL."""
    rows = [v for v in versions if v.withdrawn_at is None and v.effective_from <= now]
    return {v.page_id: v for v in sorted(rows, key=lambda v: (v.effective_from, v.number))}
