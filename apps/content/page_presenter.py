"""One path from a version, a draft or posted text to what `storefront/pages/_page.html` reads
(plan-009 slice B), and the links the storefront shell shows."""

from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache

from django.urls import reverse
from django.utils import translation
from django.utils.safestring import SafeString, mark_safe

from apps.shop.models import ShopSettings

from . import live_fields, page_html
from .legal import LegalCodes
from .page_models import Page, PageImage, PageKind, PageVersion, SystemKey
from .page_rules import PLAIN_SHAPE, SYSTEM_PAGES, FaqItem, LeadImage, PageContent
from .page_selectors import LiveLinks

__all__ = [
    "FOOTER_MAX", "FaqItem", "FaqView", "FooterLink", "LeadImage", "PageContent", "PageLinks",
    "PageView", "VersionMeta", "content_of_page", "content_of_version", "links_for", "meta_of",
    "page_url",
    "view_of",
]  # fmt: skip


FOOTER_MAX = 5  # links in the footer "Information" column


@dataclass(frozen=True)
class VersionMeta:
    number: int
    code: str
    effective_from: datetime
    published_at: datetime
    pk: int = 0  # with `digest`: the render cache key
    digest: str = ""


@dataclass(frozen=True)
class FaqView:
    question: str
    answer: SafeString
    question_lang: str = ""  # "it" when the Italian text stands in on an EN page
    answer_lang: str = ""


@dataclass(frozen=True)
class PageView:
    key: str  # "" = custom
    kind: str
    shape: str  # legal | plain | faq | about
    lang: str  # it | en
    title: str
    meta: str
    body: SafeString
    faq: tuple[FaqView, ...] = ()
    lead_image: LeadImage | None = None
    version: VersionMeta | None = None
    title_lang: str = ""  # "it" = fallback text: the block carries lang="it"
    meta_lang: str = ""
    body_lang: str = ""


@dataclass(frozen=True)
class FooterLink:
    key: str  # "faq" | "shipping" | "returns" | "custom"
    title: str
    href: str
    lang: str = ""  # "it" = the title is the Italian fallback


@dataclass(frozen=True)
class PageLinks:
    codes: LegalCodes
    info: tuple[FooterLink, ...]  # FAQ, shipping, returns (live), then custom
    cookie: str  # "" = not live
    faq: str  # "" = not live
    corporate: str  # the page, or the contact page until it is live

    @property
    def info_shown(self) -> tuple[FooterLink, ...]:
        return self.info[:FOOTER_MAX]


# --- content ----------------------------------------------------------------------------------
def _lead(image: PageImage | None) -> LeadImage | None:
    if image is None:
        return None
    return LeadImage(url=image.file.url, width=image.width, height=image.height)


def _content(row: Page | PageVersion) -> PageContent:
    faq = tuple(
        FaqItem(**{k: str(item.get(k, "")) for k in ("q_it", "q_en", "a_it", "a_en")})
        for item in row.faq
    )
    return PageContent(
        title_it=row.title_it,
        title_en=row.title_en,
        meta_it=row.meta_it,
        meta_en=row.meta_en,
        body_it=row.body_it,
        body_en=row.body_en,
        faq=faq,
        lead_image_id=row.lead_image_id,
        lead_image=_lead(row.lead_image) if row.lead_image_id else None,
    )


def content_of_page(page: Page) -> PageContent:
    """The draft."""
    return _content(page)


def content_of_version(version: PageVersion) -> PageContent:
    return _content(version)


def meta_of(version: PageVersion) -> VersionMeta:
    return VersionMeta(
        number=version.number,
        code=version.code,
        effective_from=version.effective_from,
        published_at=version.published_at,
        pk=version.pk,
        digest=version.digest,
    )


# --- view -------------------------------------------------------------------------------------
def _lang(lang: str) -> str:
    return "en" if (lang or "").lower().startswith("en") else "it"


def _clean(html: str, profile: page_html.Profile) -> str:
    return page_html.sanitize(html, profile=profile, images=None).html


@dataclass(frozen=True)
class _Texts:
    """The stored texts of one page in one language; only `key` is compared."""

    key: tuple[int, str, str]  # version pk, version digest, language
    body: str = field(compare=False)
    answers: tuple[str, ...] = field(compare=False)


def _clean_texts(texts: _Texts) -> tuple[str, tuple[str, ...]]:
    return (
        _clean(texts.body, page_html.Profile.FULL),
        tuple(_clean(a, page_html.Profile.MINI) for a in texts.answers),
    )


# Versions never change, so a whole page of one is sanitised once per language. Drafts and
# posted text are never cached.
_clean_version = lru_cache(maxsize=32)(_clean_texts)


def view_of(
    content: PageContent,
    *,
    key: str,
    kind: str,
    lang: str,
    shop: ShopSettings,
    version: VersionMeta | None = None,
) -> PageView:
    """`content` = a version, the draft or posted (sanitised) text. EN falls back to IT per
    field. Bodies are sanitised again here, then the live fields are filled in."""
    code = _lang(lang)
    values: dict[str, dict[str, str]] = {}

    def pick(en: str, it: str, *, html: bool = False) -> tuple[str, str]:
        """(text, lang flag)."""
        if code == "it":
            return it, ""
        empty = page_html.is_empty(en) if html else not en.strip()
        if not empty:
            return en, ""
        return it, "it" if it.strip() else ""

    def render(cleaned: str, flag: str) -> SafeString:
        if not cleaned:
            return mark_safe("")
        language = flag or code
        if language not in values:
            values[language] = live_fields.values_for(shop, language)
        return live_fields.render(cleaned, values[language])

    title, title_lang = pick(content.title_en, content.title_it)
    meta, meta_lang = pick(content.meta_en, content.meta_it)
    body, body_lang = pick(content.body_en, content.body_it, html=True)
    items = [
        (pick(item.q_en, item.q_it), pick(item.a_en, item.a_it, html=True)) for item in content.faq
    ]
    items = [(q, a) for q, a in items if q[0]]
    cached = version is not None and bool(version.pk and version.digest)
    key_of = (version.pk, version.digest, code) if version is not None else (0, "", code)
    texts = _Texts(key_of, body, tuple(answer for _, (answer, _) in items))
    clean_body, clean_answers = (_clean_version if cached else _clean_texts)(texts)
    faq = tuple(
        FaqView(question, render(cleaned, a_lang), q_lang, a_lang)
        for ((question, q_lang), (_, a_lang)), cleaned in zip(items, clean_answers, strict=True)
    )
    spec = SYSTEM_PAGES.get(key)
    return PageView(
        key=key,
        kind=kind,
        shape=spec.shape if spec else PLAIN_SHAPE,
        lang=code,
        title=title,
        meta=meta,
        body=render(clean_body, body_lang),
        faq=faq,
        lead_image=content.lead_image,
        version=version,
        title_lang=title_lang,
        meta_lang=meta_lang,
        body_lang=body_lang,
    )


# --- links ------------------------------------------------------------------------------------
def page_url(kind: str, key_or_slug: str, lang: str) -> str:
    """The storefront address of a page in this language."""
    with translation.override(_lang(lang)):
        if kind == PageKind.CUSTOM:
            return reverse("storefront:custom_page", args=[key_or_slug])
        return reverse(SYSTEM_PAGES[key_or_slug].url_name)


_INFO_KEYS = (SystemKey.FAQ, SystemKey.SHIPPING, SystemKey.RETURNS)


def links_for(live: LiveLinks, lang: str) -> PageLinks:
    """`page_selectors.page_links` in this language."""
    code = _lang(lang)
    system = {r.key: r for r in live.rows if r.kind == PageKind.SYSTEM}
    custom = sorted(
        (r for r in live.rows if r.kind == PageKind.CUSTOM and r.in_footer),
        key=lambda r: r.page_id,
    )
    info = [system[k] for k in _INFO_KEYS if k in system] + custom

    def footer(row_key: str, slug: str, title_it: str, title_en: str) -> FooterLink:
        title, flag = title_it, ""
        if code == "en":
            title, flag = (title_en, "") if title_en.strip() else (title_it, "it")
        kind = PageKind.SYSTEM if row_key else PageKind.CUSTOM
        return FooterLink(row_key or "custom", title, page_url(kind, row_key or slug, code), flag)

    def system_href(key: str) -> str:
        return page_url(PageKind.SYSTEM, key, code) if key in system else ""

    corporate = system_href(SystemKey.CORPORATE)
    if not corporate:
        with translation.override(code):
            corporate = reverse("storefront:contact")
    return PageLinks(
        codes=live.codes,
        info=tuple(footer(r.key, r.slug, r.title_it, r.title_en) for r in info),
        cookie=system_href(SystemKey.COOKIE),
        faq=system_href(SystemKey.FAQ),
        corporate=corporate,
    )
