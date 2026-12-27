"""Content page writes (plan-009 slice B): draft, starter, publish, withdraw, restore, delete.

Owner-only, re-checked on a fresh actor inside the transaction; every write locks the one page
row. Writes that change image references also take the image lock, so the orphan purge never
deletes an image a concurrent save is about to use. Audit rows hold ids, key, number, code and
field names, never texts.
"""

import contextlib
import io
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO, Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, connection, transaction
from django.db.models import Max
from django.utils import timezone
from PIL import Image

from apps.accounts.actors import SYSTEM
from apps.audit.services import log_activity
from apps.core.imaging import ImageRejected, normalize_banner
from apps.core.uploads import validate_image_upload

from .. import banner_rules, live_fields, page_html, page_rules, page_selectors
from ..errors import PageInvalid, PageNotFound, PageStateError, StalePage
from ..page_models import BODY_MAX, Page, PageImage, PageKind, PageVersion, SystemKey
from ..page_rules import FaqItem, LeadImage, PageContent
from ._common import require_owner

STARTERS = Path(__file__).resolve().parent.parent / "starters"
IMAGE_LOCK = "content:page-images"
TITLE_MAX, META_MAX = 120, 160
RAW_MAX = 200_000  # a raw body over this is not even parsed
# a checkout reading the codes just before a version starts must not see it withdrawn after
WITHDRAW_MARGIN = timedelta(minutes=1)
QUESTION_MAX, ANSWER_MAX, FAQ_MAX = 200, 20_000, 60
IMAGE_SIDE = 1600  # long side of a stored body / lead image
_TEXT_FIELDS = (
    "title_it", "title_en", "meta_it", "meta_en", "body_it", "body_en",
)  # fmt: skip
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f]")

Errors = dict[str, list[str]]


@dataclass(frozen=True)
class FaqInput:
    q_it: str = ""
    q_en: str = ""
    a_it: str = ""
    a_en: str = ""


@dataclass(frozen=True)
class PageInput:
    title_it: str = ""
    title_en: str = ""
    meta_it: str = ""
    meta_en: str = ""
    body_it: str = ""
    body_en: str = ""
    faq: tuple[FaqInput, ...] = ()
    lead_image_id: int | None = None
    slug: str = ""
    in_footer: bool = False


@dataclass(frozen=True)
class CleanedInput:
    content: PageContent
    warnings: tuple[str, ...]
    errors: Errors
    image_ids: tuple[int, ...] = ()  # the images the bodies use


@dataclass(frozen=True)
class Saved:
    page: Page
    warnings: tuple[str, ...]


def _err(errors: Errors, field: str, message: str) -> None:
    errors.setdefault(field, []).append(message)


# --- input ------------------------------------------------------------------------------------
def _plain(value: str) -> str:
    """One line of plain text."""
    return " ".join(_CONTROL.sub("", value or "").split())


def clean_input(data: PageInput, *, kind: str, key: str) -> CleanedInput:
    """What would be stored, with field errors and editor warnings. No writes: used by save and
    by the preview. The content is always sanitised, also when there are errors."""
    errors: Errors = {}
    warnings: list[str] = []
    used_urls: set[str] = set()

    raw_faq = data.faq if key == SystemKey.FAQ else ()
    if len(raw_faq) > FAQ_MAX:
        _err(errors, "faq", f"At most {FAQ_MAX} questions.")
        raw_faq = raw_faq[:FAQ_MAX]

    bodies = {  # each parsed once: for its pictures, then sanitised
        name: page_html.parse(getattr(data, name))
        for name in ("body_it", "body_en")
        if len(getattr(data, name)) <= RAW_MAX
    }
    known = page_selectors.images_by_url({u for doc in bodies.values() for u in doc.image_srcs})
    sizes = {url: (img.width, img.height) for url, img in known.items()}

    def html(field: str, raw: str, profile: page_html.Profile, limit: int) -> str:
        if len(raw) > RAW_MAX:
            _err(errors, field, "This text is too long.")
            return ""
        done = page_html.sanitize(bodies.get(field) or raw, profile=profile, images=sizes)
        warnings.extend(done.problems)
        warnings.extend(f"Unknown live field: [{t}]" for t in live_fields.unknown(done.html))
        used_urls.update(done.image_urls)
        if len(done.html) > limit:
            _err(errors, field, f"At most {limit} characters.")
        return done.html

    texts: dict[str, str] = {}
    for name, limit in (
        ("title_it", TITLE_MAX),
        ("title_en", TITLE_MAX),
        ("meta_it", META_MAX),
        ("meta_en", META_MAX),
    ):
        texts[name] = _plain(getattr(data, name))
        if len(texts[name]) > limit:
            _err(errors, name, f"At most {limit} characters.")
    for name in ("body_it", "body_en"):
        texts[name] = html(name, getattr(data, name), page_html.Profile.FULL, BODY_MAX)

    faq: list[FaqItem] = []
    for item in raw_faq:
        q_it, q_en = _plain(item.q_it), _plain(item.q_en)
        if max(len(q_it), len(q_en)) > QUESTION_MAX:
            _err(errors, "faq", f"A question has at most {QUESTION_MAX} characters.")
        cleaned = FaqItem(
            q_it=q_it,
            q_en=q_en,
            a_it=html("faq", item.a_it, page_html.Profile.MINI, ANSWER_MAX),
            a_en=html("faq", item.a_en, page_html.Profile.MINI, ANSWER_MAX),
        )
        if cleaned != FaqItem():
            faq.append(cleaned)

    lead_id = data.lead_image_id if key == SystemKey.ABOUT else None
    lead: LeadImage | None = None
    if lead_id is not None:
        image = PageImage.objects.filter(pk=lead_id).first()
        if image is None:
            _err(errors, "lead_image_id", "This image does not exist. Choose it again.")
            lead_id = None
        else:
            lead = LeadImage(url=image.file.url, width=image.width, height=image.height)

    return CleanedInput(
        content=PageContent(faq=tuple(faq), lead_image_id=lead_id, lead_image=lead, **texts),
        warnings=tuple(dict.fromkeys(warnings)),
        errors=errors,
        image_ids=tuple(sorted(img.pk for url, img in known.items() if url in used_urls)),
    )


def _values(cleaned: CleanedInput) -> dict[str, Any]:
    """The draft columns of a cleaned content."""
    content = cleaned.content
    return {
        **{name: getattr(content, name) for name in _TEXT_FIELDS},
        "faq": [
            {"q_it": i.q_it, "q_en": i.q_en, "a_it": i.a_it, "a_en": i.a_en} for i in content.faq
        ],
        "lead_image_id": content.lead_image_id,
        "draft_image_ids": list(cleaned.image_ids),
        "draft_digest": page_rules.digest(content),
    }


def _slug(raw: str, errors: Errors, *, page_id: int | None = None) -> str:
    try:
        slug = page_rules.clean_slug(raw)
    except ValueError as exc:
        _err(errors, "slug", str(exc))
        return ""
    others = Page.objects.filter(kind=PageKind.CUSTOM, slug=slug)
    if page_id is not None:
        others = others.exclude(pk=page_id)
    if others.exists():
        _err(errors, "slug", _SLUG_TAKEN)
    return slug


_SLUG_TAKEN = "Another page already uses this address."


# --- shared -----------------------------------------------------------------------------------
def _lock_images() -> None:
    """Held to the end of the transaction; taken before the row lock."""
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [IMAGE_LOCK])


def _lock(page_id: int) -> Page:
    try:
        return Page.objects.select_for_update().get(pk=page_id)
    except Page.DoesNotExist:
        raise PageNotFound() from None


def _lock_fresh(page_id: int, loaded_at: datetime) -> Page:
    page = _lock(page_id)
    if loaded_at != page.updated_at:
        raise StalePage()
    return page


def _user(actor: Any) -> Any:
    return None if actor is SYSTEM else actor


def _audit(actor: Any, action: str, page: Page, **data: Any) -> None:
    """One ActivityLog row (AC17): ids, key, number, code, field names; never texts."""
    log_activity(
        f"content.page.{action}",
        actor=_user(actor),
        obj=page,
        data={"page_id": page.pk, "key": page.key, **data},
    )


def _save(page: Page, fields: list[str]) -> None:
    page.updated_at = timezone.now()
    page.save(update_fields=[*fields, "updated_at"])


# --- writes -----------------------------------------------------------------------------------
def create_custom_page(*, actor: Any, data: PageInput) -> Saved:
    """A new custom page (draft only). 422 `PageInvalid`."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        _lock_images()
        cleaned = clean_input(data, kind=PageKind.CUSTOM, key="")
        errors = dict(cleaned.errors)
        slug = _slug(data.slug, errors)
        if errors:
            raise PageInvalid(errors)
        now = timezone.now()
        try:
            with transaction.atomic():  # a concurrent page with the same address
                page = Page.objects.create(
                    kind=PageKind.CUSTOM,
                    slug=slug,
                    in_footer=bool(data.in_footer),
                    created_by=_user(who),
                    created_at=now,
                    updated_at=now,
                    **_values(cleaned),
                )
        except IntegrityError as exc:
            if "content_page_custom_slug" not in str(exc):
                raise
            raise PageInvalid({"slug": [_SLUG_TAKEN]}) from None
        _audit(who, "created", page)
        return Saved(page, cleaned.warnings)


def save_draft(page_id: int, *, actor: Any, loaded_at: datetime, data: PageInput) -> Saved:
    """Save the draft (lenient: nothing is required). For a custom page also the address (locked
    after the first publish) and the footer switch, which act at once. 409 stale; 422."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        _lock_images()
        page = _lock_fresh(page_id, loaded_at)
        cleaned = clean_input(data, kind=page.kind, key=page.key)
        errors = dict(cleaned.errors)
        values = _values(cleaned)
        if page.kind == PageKind.CUSTOM:
            values["in_footer"] = bool(data.in_footer)
            raw = data.slug.strip().lower()
            if page.first_published_at is None:
                values["slug"] = _slug(data.slug, errors, page_id=page.pk)
            elif raw and raw != page.slug:  # a read-only field may post the old value
                _err(errors, "slug", "The address cannot change after the first publish.")
        if errors:
            raise PageInvalid(errors)
        changed = [f for f, value in values.items() if getattr(page, f) != value]
        if not changed:
            return Saved(page, cleaned.warnings)
        for field in changed:
            setattr(page, field, values[field])
        try:
            with transaction.atomic():
                _save(page, changed)
        except IntegrityError as exc:
            if "content_page_custom_slug" not in str(exc):
                raise
            raise PageInvalid({"slug": [_SLUG_TAKEN]}) from None
        _audit(who, "updated", page, fields=[f for f in changed if f != "draft_digest"])
        return Saved(page, cleaned.warnings)


def _starter_input(key: str) -> PageInput | None:
    """The suggested text of a system page from the repo files."""
    spec = page_rules.SYSTEM_PAGES.get(key)
    if spec is None:
        return None
    try:
        body_it = (STARTERS / f"{key}.it.html").read_text(encoding="utf-8")
        body_en = (STARTERS / f"{key}.en.html").read_text(encoding="utf-8")
        faq: tuple[FaqInput, ...] = ()
        if key == SystemKey.FAQ:
            items = json.loads((STARTERS / "faq.json").read_text(encoding="utf-8"))
            faq = tuple(FaqInput(**item) for item in items)
    except FileNotFoundError:
        return None
    return PageInput(
        title_it=spec.title_it, title_en=spec.title_en, body_it=body_it, body_en=body_en, faq=faq
    )


def load_starter(page_id: int, *, actor: Any, loaded_at: datetime) -> Page:
    """Fill an empty draft with the suggested text. 409 stale / not empty / no starter."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        _lock_images()
        page = _lock_fresh(page_id, loaded_at)
        if page.draft_digest:
            raise PageStateError("The draft is not empty.")
        data = _starter_input(page.key)
        if data is None:
            raise PageStateError("This page has no suggested text.")
        values = _values(clean_input(data, kind=page.kind, key=page.key))
        for field, value in values.items():
            setattr(page, field, value)
        _save(page, list(values))
        _audit(who, "starter_loaded", page)
        return page


def _latest_standing(page: Page) -> PageVersion | None:
    """The non-withdrawn version with the highest number."""
    return page.versions.filter(withdrawn_at__isnull=True).order_by("-number").first()


def publish_page(
    page_id: int, *, actor: Any, loaded_at: datetime, effective_from: datetime | None
) -> PageVersion:
    """A new immutable version from the draft. 409 stale / nothing changed; 422 missing fields
    or a date more than a year ahead."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        _lock_images()
        page = _lock_fresh(page_id, loaded_at)
        now = timezone.now()  # after the lock: a version is never back-dated
        content = PageContent(
            title_it=page.title_it,
            body_it=page.body_it,
            faq=tuple(FaqItem(**item) for item in page.faq),
        )
        errors = page_rules.missing_for_publish(page, content)
        try:
            start = page_rules.effective_from(effective_from, now)
        except ValueError as exc:
            errors["effective_from"] = [str(exc)]
        if errors:
            raise PageInvalid(errors)
        if page.draft_digest == page.published_digest:
            latest = _latest_standing(page)
            raise PageStateError(f"Nothing changed since version {latest.number if latest else 0}.")
        number = (page.versions.aggregate(n=Max("number"))["n"] or 0) + 1
        version = PageVersion.objects.create(
            page=page,
            number=number,
            code=page_rules.code_for(page, number),
            title_it=page.title_it,
            title_en=page.title_en,
            meta_it=page.meta_it,
            meta_en=page.meta_en,
            body_it=page.body_it,
            body_en=page.body_en,
            faq=page.faq,
            lead_image_id=page.lead_image_id,
            image_ids=page.draft_image_ids,
            digest=page.draft_digest,
            effective_from=start,
            published_at=now,
            published_by=_user(who),
        )
        page.published_digest = page.draft_digest
        page.first_published_at = page.first_published_at or now
        _save(page, ["published_digest", "first_published_at"])
        _audit(
            who,
            "published",
            page,
            number=number,
            code=version.code,
            effective_from=start.isoformat(),
            scheduled=start > now,
        )
        return version


def withdraw_version(page_id: int, number: int, *, actor: Any) -> PageVersion:
    """Cancel a scheduled version. 409 once it is in force, about to be, or withdrawn."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        page = _lock(page_id)
        version = page_selectors.get_version(page.pk, number)
        now = timezone.now()
        if version.withdrawn_at is not None or version.effective_from <= now:
            raise PageStateError("Only a scheduled version can be withdrawn.")
        if version.effective_from <= now + WITHDRAW_MARGIN:
            raise PageStateError("Too close to its start time")
        version.withdrawn_at = now
        version.save(update_fields=["withdrawn_at"])
        latest = _latest_standing(page)
        page.published_digest = latest.digest if latest else ""
        _save(page, ["published_digest"])
        _audit(who, "withdrawn", page, number=number, code=version.code)
        return version


def restore_version(page_id: int, number: int, *, actor: Any, loaded_at: datetime) -> Page:
    """Copy a version into the draft. 409 stale."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        _lock_images()
        page = _lock_fresh(page_id, loaded_at)
        version = page_selectors.get_version(page.pk, number)
        values = {
            **{f: getattr(version, f) for f in (*_TEXT_FIELDS, "faq", "lead_image_id")},
            "draft_image_ids": version.image_ids,
            "draft_digest": version.digest,
        }
        for field, value in values.items():
            setattr(page, field, value)
        _save(page, list(values))
        _audit(who, "restored", page, number=number, code=version.code)
        return page


def delete_custom_page(page_id: int, *, actor: Any) -> None:
    """A custom page with its versions, at any time. 409 for a system page."""
    require_owner(actor)
    with transaction.atomic():
        who = require_owner(actor)
        page = _lock(page_id)
        if page.kind != PageKind.CUSTOM:
            raise PageStateError("A shop page cannot be deleted.")
        _audit(who, "deleted", page)
        page.versions.all().delete()
        page.delete()


# --- images -----------------------------------------------------------------------------------
def upload_page_image(*, actor: Any, file: IO[bytes]) -> PageImage:
    """Check and re-encode one picture (WebP, long side <= 1600) and store it. The file is
    removed if the transaction rolls back; an unused one is purged later. 422 `PageInvalid`."""
    require_owner(actor)
    try:  # slow work stays outside the transaction
        validate_image_upload(file, max_bytes=settings.PRODUCT_IMAGE_MAX_BYTES)
        done = normalize_banner(
            file,
            max_side=IMAGE_SIDE,
            small_side=None,
            max_pixels=settings.IMAGE_MAX_PIXELS,
            full_decode_max_pixels=banner_rules.BANNER_MAX_PIXELS,
        )
    except ValidationError as exc:
        raise PageInvalid({"image": [str(m) for m in exc.messages]}) from None
    except ImageRejected as exc:
        raise PageInvalid({"image": [str(exc)]}) from None
    with Image.open(io.BytesIO(done.main)) as stored:  # `done` holds the source size
        width, height = stored.size
    image = PageImage(width=width, height=height)
    try:
        with transaction.atomic():
            who = require_owner(actor)
            image.created_by = _user(who)
            image.file.save("page.webp", ContentFile(done.main), save=False)
            image.save()
            log_activity(
                "content.page.image_uploaded",
                actor=_user(who),
                obj=image,
                data={"image_id": image.pk},
            )
    except BaseException:
        if name := image.file.name:
            with contextlib.suppress(Exception):  # best effort: the rollback matters more
                image.file.storage.delete(name)
        raise
    return image
