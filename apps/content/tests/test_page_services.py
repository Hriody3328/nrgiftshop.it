import json
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.content import page_selectors
from apps.content.errors import (
    NotOwner,
    PageInvalid,
    PageNotFound,
    PageStateError,
    StalePage,
)
from apps.content.page_models import Page, PageVersion
from apps.content.services import pages
from apps.content.services.pages import IMAGE_LOCK, FaqInput, PageInput
from apps.content.tasks import purge_page_images

from .page_helpers import (
    draft,
    image_row,
    make_custom,
    page_input,
    publish,
    publish_system,
    system_page,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def staff(make_user):
    return make_user("staff@example.test", "staff")


def _soon(days=1):
    return timezone.now() + timedelta(days=days)


def test_every_write_is_for_the_owner(owner, staff):
    page = make_custom(owner)
    stamp = page.updated_at
    calls = [
        lambda: pages.create_custom_page(actor=staff, data=page_input(slug="x")),
        lambda: pages.save_draft(page.pk, actor=staff, loaded_at=stamp, data=page_input()),
        lambda: pages.load_starter(page.pk, actor=staff, loaded_at=stamp),
        lambda: pages.publish_page(page.pk, actor=staff, loaded_at=stamp, effective_from=None),
        lambda: pages.withdraw_version(page.pk, 1, actor=staff),
        lambda: pages.restore_version(page.pk, 1, actor=staff, loaded_at=stamp),
        lambda: pages.delete_custom_page(page.pk, actor=staff),
    ]
    for call in calls:
        with pytest.raises(NotOwner):
            call()
    assert Page.objects.filter(kind="custom").count() == 1


def test_draft_is_lenient_and_sanitised(owner):
    page = system_page("shipping")
    saved = pages.save_draft(
        page.pk,
        actor=owner,
        loaded_at=page.updated_at,
        data=PageInput(
            title_it="  Spedi\nzioni  ",
            body_it='<p onclick="x()">Ciao [nope]<script>bad()</script></p>',
            faq=(FaqInput(q_it="ignored outside the FAQ"),),
        ),
    )
    page = saved.page
    assert (page.title_it, page.body_it.strip()) == ("Spedi zioni", "<p>Ciao [nope]</p>")
    assert page.faq == []
    assert "Unknown live field: [nope]" in saved.warnings
    assert page.draft_digest and not page.published_digest


def test_stale_stamp_and_missing_page(owner):
    page = system_page("shipping")
    stamp = page.updated_at
    draft(owner, page)
    with pytest.raises(StalePage):
        pages.save_draft(page.pk, actor=owner, loaded_at=stamp, data=page_input())
    with pytest.raises(PageNotFound):
        pages.save_draft(0, actor=owner, loaded_at=stamp, data=page_input())


def test_unchanged_save_keeps_the_stamp(owner):
    page = draft(owner, system_page("shipping"))
    stamp = page.updated_at
    assert draft(owner, page).updated_at == stamp
    assert ActivityLog.objects.filter(action="content.page.updated").count() == 1


def test_long_fields_are_refused(owner):
    page = system_page("shipping")
    data = page_input(title_it="t" * 121, meta_en="m" * 161, body_it=f"<p>{'x' * 100_001}</p>")
    with pytest.raises(PageInvalid) as caught:
        pages.save_draft(page.pk, actor=owner, loaded_at=page.updated_at, data=data)
    assert set(caught.value.errors) == {"title_it", "meta_en", "body_it"}
    too_big = pages.clean_input(page_input(body_it="x" * 200_001), kind="system", key="shipping")
    assert too_big.content.body_it == "" and "body_it" in too_big.errors


def test_known_images_are_kept_and_recorded(owner):
    image = image_row()
    unknown = f"/media/pages/{'b' * 32}.webp"
    body = f'<p><img src="{image.file.url}" alt="a"></p><p><img src="{unknown}"></p>'
    page = draft(owner, system_page("about"), body_it=body, lead_image_id=image.pk)
    assert page.draft_image_ids == [image.pk]
    assert image.file.url in page.body_it and "b" * 32 not in page.body_it
    assert page.lead_image_id == image.pk
    version = publish(owner, page)
    assert (version.image_ids, version.lead_image_id) == ([image.pk], image.pk)
    missing = pages.clean_input(page_input(lead_image_id=999_999), kind="system", key="about")
    assert "lead_image_id" in missing.errors and missing.content.lead_image_id is None


def test_publish_makes_numbered_versions(owner):
    page = draft(owner, system_page("terms"))
    first = publish(owner, page)
    assert (first.number, first.code, first.published_by) == (1, "terms-v1", owner)
    assert first.effective_from <= timezone.now()
    assert page.published_digest == page.draft_digest == first.digest
    assert page.first_published_at == first.published_at
    with pytest.raises(PageStateError, match="Nothing changed since version 1"):
        publish(owner, page)
    draft(owner, page, body_it="<p>due</p>")
    assert publish(owner, page).code == "terms-v2"


def test_publish_requirements_and_date(owner):
    page = system_page("shipping")
    with pytest.raises(PageInvalid) as caught:
        publish(owner, page)
    assert set(caught.value.errors) == {"title_it", "body_it"}
    draft(owner, page)
    with pytest.raises(PageInvalid) as caught:
        publish(owner, page, _soon(366))
    assert set(caught.value.errors) == {"effective_from"}
    assert publish(owner, page, _soon(-3)).effective_from <= timezone.now()


def test_faq_publish(owner):
    page = system_page("faq")
    saved = pages.save_draft(
        page.pk,
        actor=owner,
        loaded_at=page.updated_at,
        data=PageInput(
            title_it="Domande",
            faq=(FaqInput(q_it="Uno?", a_it="<h2>Sì</h2>"), FaqInput()),
        ),
    )
    (item,) = saved.page.faq
    assert {**item, "a_it": item["a_it"].strip()} == {
        "q_it": "Uno?", "q_en": "", "a_it": "<p>Sì</p>", "a_en": "",
    }  # fmt: skip
    assert publish(owner, saved.page).faq == saved.page.faq


def test_withdraw_only_scheduled_and_numbers_are_not_reused(owner):
    page = draft(owner, system_page("terms"))
    publish(owner, page)
    with pytest.raises(PageStateError):
        pages.withdraw_version(page.pk, 1, actor=owner)
    draft(owner, page, body_it="<p>due</p>")
    second = publish(owner, page, _soon())
    withdrawn = pages.withdraw_version(page.pk, 2, actor=owner)
    assert withdrawn.withdrawn_at is not None
    page.refresh_from_db()
    assert page.published_digest == PageVersion.objects.get(page=page, number=1).digest
    with pytest.raises(PageStateError):
        pages.withdraw_version(page.pk, 2, actor=owner)
    third = publish(owner, page)
    assert (third.number, third.digest) == (3, second.digest)
    with pytest.raises(PageNotFound):
        pages.withdraw_version(page.pk, 9, actor=owner)


def test_withdraw_is_refused_just_before_the_start(owner):
    page = draft(owner, system_page("terms"))
    publish(owner, page, timezone.now() + timedelta(seconds=50))
    with pytest.raises(PageStateError, match="Too close to its start time"):
        pages.withdraw_version(page.pk, 1, actor=owner)
    assert PageVersion.objects.get(page=page).withdrawn_at is None
    draft(owner, page, body_it="<p>due</p>")
    publish(owner, page, timezone.now() + timedelta(minutes=2))
    assert pages.withdraw_version(page.pk, 2, actor=owner).withdrawn_at is not None


def test_withdrawing_the_only_version_clears_the_published_digest(owner):
    page = draft(owner, system_page("cookie"))
    publish(owner, page, _soon())
    pages.withdraw_version(page.pk, 1, actor=owner)
    page.refresh_from_db()
    assert page.published_digest == ""


def test_restore_copies_a_version_into_the_draft(owner):
    page = draft(owner, system_page("terms"), body_it="<p>uno</p>")
    first = publish(owner, page)
    page = draft(owner, page, body_it="<p>due</p>")
    stale = page.updated_at - timedelta(seconds=1)
    with pytest.raises(StalePage):
        pages.restore_version(page.pk, 1, actor=owner, loaded_at=stale)
    page = pages.restore_version(page.pk, 1, actor=owner, loaded_at=page.updated_at)
    assert (page.body_it.strip(), page.draft_digest) == ("<p>uno</p>", first.digest)


@pytest.mark.parametrize(
    "key", ["privacy", "cookie", "terms", "returns", "shipping", "faq", "about", "corporate"]
)
def test_starters_load_into_an_empty_draft_and_can_be_published(owner, key):
    page = system_page(key)
    page = pages.load_starter(page.pk, actor=owner, loaded_at=page.updated_at)
    assert page.title_it and page.body_it and page.draft_digest
    if key == "faq":
        assert page.faq
    with pytest.raises(PageStateError):
        pages.load_starter(page.pk, actor=owner, loaded_at=page.updated_at)
    cleaned = pages.clean_input(
        PageInput(body_it=page.body_it, body_en=page.body_en), kind="system", key=key
    )
    assert cleaned.warnings == ()
    assert publish(owner, page).number == 1


def test_a_custom_page_has_no_starter(owner):
    page = make_custom(owner, title_it="", body_it="")
    with pytest.raises(PageStateError, match="no suggested text"):
        pages.load_starter(page.pk, actor=owner, loaded_at=page.updated_at)


def test_custom_page_slug_rules(owner):
    page = make_custom(owner, "news", in_footer=True)
    assert (page.slug, page.in_footer, page.created_by) == ("news", True, owner)
    for bad in ("", "Bad slug", "news"):
        with pytest.raises(PageInvalid) as caught:
            make_custom(owner, bad)
        assert set(caught.value.errors) == {"slug"}
    make_custom(owner, "other")
    with pytest.raises(PageInvalid):
        draft(owner, page, slug="other")
    page = draft(owner, page, slug="renamed", in_footer=False)
    assert (page.slug, page.in_footer) == ("renamed", False)
    assert publish(owner, page).code == f"p{page.pk}-v1"
    with pytest.raises(PageInvalid) as caught:
        draft(owner, page, slug="again")
    assert set(caught.value.errors) == {"slug"}
    assert draft(owner, page, slug="", title_it="Nuovo").slug == "renamed"


def test_delete_custom_page_only(owner):
    page = make_custom(owner)
    publish(owner, page)
    pages.delete_custom_page(page.pk, actor=owner)
    assert not Page.objects.filter(pk=page.pk).exists()
    assert not PageVersion.objects.exists()
    with pytest.raises(PageStateError):
        pages.delete_custom_page(system_page("terms").pk, actor=owner)


def test_audit_rows_hold_no_text(owner):
    page = make_custom(owner, "segreto-slug", title_it="Segreto", body_it="<p>Segreto</p>")
    draft(owner, page, slug="segreto-slug", title_it="Segreto2", body_it="<p>Segreto</p>")
    publish(owner, page, _soon())
    pages.withdraw_version(page.pk, 1, actor=owner)
    page.refresh_from_db()
    pages.restore_version(page.pk, 1, actor=owner, loaded_at=page.updated_at)
    pages.delete_custom_page(page.pk, actor=owner)
    other = system_page("shipping")
    pages.load_starter(other.pk, actor=owner, loaded_at=other.updated_at)
    rows = list(ActivityLog.objects.filter(action__startswith="content.page."))
    assert {r.action.rsplit(".", 1)[1] for r in rows} == {
        "created", "updated", "starter_loaded", "published", "withdrawn", "restored", "deleted",
    }  # fmt: skip
    dumped = json.dumps([r.data for r in rows])
    assert "Segreto" not in dumped and "segreto" not in dumped and "Consegn" not in dumped
    assert all(r.object_type == "content.page" and r.data["page_id"] for r in rows)


def _draft_save(owner):
    page = system_page("shipping")
    return lambda: pages.save_draft(
        page.pk, actor=owner, loaded_at=page.updated_at, data=page_input()
    )


def _publish(owner):
    page = draft(owner, system_page("shipping"))
    return lambda: publish(owner, page)


def _restore(owner):
    page = draft(owner, system_page("shipping"))
    publish(owner, page)
    return lambda: pages.restore_version(page.pk, 1, actor=owner, loaded_at=page.updated_at)


def _create(owner):
    return lambda: make_custom(owner)


def _starter(owner):
    page = system_page("shipping")
    return lambda: pages.load_starter(page.pk, actor=owner, loaded_at=page.updated_at)


def _purge(owner):
    return purge_page_images


@pytest.mark.parametrize("prepare", [_draft_save, _publish, _restore, _create, _starter, _purge])
def test_image_writes_take_the_image_lock(owner, prepare):
    write = prepare(owner)
    with CaptureQueriesContext(connection) as ctx:
        write()
    lock = "pg_advisory_xact_lock(hashtext("
    assert any(lock in q["sql"] and IMAGE_LOCK in q["sql"] for q in ctx.captured_queries)


def test_publish_system_helper_stamps_the_live_codes(owner):
    publish_system(owner, "privacy")
    assert page_selectors.live_codes(timezone.now()).privacy == "privacy-v1"
