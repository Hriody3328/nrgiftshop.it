import io
import json
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.content import banner_rules
from apps.content.errors import (
    BannerInvalid,
    BannerNotFound,
    BannerStateError,
    NotOwner,
    StaleBanner,
)
from apps.content.models import Banner
from apps.content.services import banners as svc

from .banner_helpers import banner_input, image_file, make_banner, make_live, row

pytestmark = pytest.mark.django_db
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path), "base_url": "/media/"},
        },
    }
    return tmp_path


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


def _files(media):
    return sorted(p.name for p in media.rglob("*.webp"))


def _update(b, owner, **over):
    over.setdefault("image", None)
    data = banner_input(b.slot, **over)
    return svc.update_banner(b.pk, actor=owner, loaded_at=b.updated_at, data=data)


def test_create_is_a_draft_with_files_and_luma(owner, media):
    b = make_banner(owner, image_mobile=image_file((1080, 1350), (250, 250, 250)))
    b.refresh_from_db()
    assert b.status == "draft" and b.created_by == owner and b.published_at is None
    for f in (b.image, b.image_small, b.image_mobile):
        assert f.name.startswith("banners/") and f.name.endswith(".webp")
        assert f.storage.exists(f.name)
    assert (b.image_w, b.image_h, b.mobile_w, b.mobile_h) == (1920, 800, 1080, 1350)
    assert b.image_luma == [20] * 9 and b.mobile_luma == [250] * 9
    assert len(_files(media)) == 3


def test_drafts_need_only_slot_and_name(owner):
    b = svc.create_banner(actor=owner, data=svc.BannerInput(slot="promo_a", name=" Idea "))
    assert b.name == "Idea" and not b.image
    b = svc.create_banner(
        actor=owner, data=svc.BannerInput(slot="hero", name="x", cta_kind="category")
    )
    assert (b.cta_kind, b.cta_ref) == ("category", "")


def test_field_errors_are_collected_and_no_file_stays(owner, media):
    with pytest.raises(BannerInvalid) as exc:
        make_banner(
            owner,
            name="  ",
            headline_it="x" * 71,
            cta_kind="path",
            cta_ref="//evil",
            tone="pink",
            starts_at=timezone.now() + DAY,
            ends_at=timezone.now(),
            image_mobile=image_file((100, 100)),
        )
    assert exc.value.status == 422
    assert set(exc.value.errors) == {
        "name", "headline_it", "cta_ref", "tone", "ends_at", "image_mobile",
    }  # fmt: skip
    assert not Banner.objects.exists() and _files(media) == []


@pytest.mark.parametrize("file", [io.BytesIO(b"<svg></svg>"), io.BytesIO(b"")])
def test_bad_upload_is_refused(owner, file):
    with pytest.raises(BannerInvalid) as exc:
        make_banner(owner, image=file)
    assert list(exc.value.errors) == ["image"]


def test_bad_slot(owner):
    with pytest.raises(BannerInvalid) as exc:
        svc.create_banner(actor=owner, data=svc.BannerInput(slot="side", name="x"))
    assert list(exc.value.errors) == ["slot"]


def test_promo_drops_the_hero_fields(owner):
    b = make_banner(owner, "promo_a", eyebrow_it="x", accent_it="y", cta2_kind="shop")
    assert (b.eyebrow_it, b.accent_it, b.cta2_kind) == ("", "", "")


@pytest.mark.parametrize("who", ["staff", "customer"])
def test_only_the_owner_writes(make_user, owner, who):
    b = make_banner(owner)
    other = make_user(f"{who}@example.test", who)
    calls = [
        lambda: make_banner(other),
        lambda: svc.update_banner(b.pk, actor=other, loaded_at=b.updated_at, data=banner_input()),
        lambda: svc.publish_banner(b.pk, actor=other, loaded_at=b.updated_at),
        lambda: svc.end_banner(b.pk, actor=other),
        lambda: svc.unpublish_banner(b.pk, actor=other),
        lambda: svc.duplicate_banner(b.pk, actor=other),
        lambda: svc.delete_banner(b.pk, actor=other),
    ]
    for call in calls:
        with pytest.raises(NotOwner):
            call()
    assert Banner.objects.count() == 1


def test_deactivated_owner_is_refused(owner):
    type(owner).objects.filter(pk=owner.pk).update(is_active=False)
    with pytest.raises(NotOwner):
        make_banner(owner)


def test_missing_banner(owner):
    with pytest.raises(BannerNotFound):
        svc.delete_banner(999, actor=owner)


def test_update_is_stale_guarded(owner):
    b = make_banner(owner)
    with pytest.raises(StaleBanner):
        svc.update_banner(
            b.pk, actor=owner, loaded_at=b.updated_at - DAY, data=banner_input(image=None)
        )


def test_update_without_changes_keeps_the_stamp(owner):
    b = make_banner(owner)
    assert _update(b, owner).updated_at == b.updated_at
    assert not ActivityLog.objects.filter(action="content.banner.updated").exists()


def test_slot_cannot_change(owner):
    b = make_banner(owner)
    with pytest.raises(BannerInvalid) as exc:
        svc.update_banner(
            b.pk, actor=owner, loaded_at=b.updated_at, data=banner_input("promo_a", image=None)
        )
    assert list(exc.value.errors) == ["slot"]


def test_replaced_images_are_deleted_on_commit(owner, media, django_capture_on_commit_callbacks):
    b = make_banner(owner, image_mobile=image_file((1080, 1350)))
    old = _files(media)
    with django_capture_on_commit_callbacks(execute=True):
        b = _update(b, owner, image=image_file((1600, 800)), remove_image_mobile=True)
    assert not b.image_mobile and b.mobile_w is None and b.mobile_luma == []
    assert len(_files(media)) == 2 and not set(old) & set(_files(media))
    assert b.image_w == 1600


def test_rollback_removes_the_new_files_and_keeps_the_old(owner, media, monkeypatch):
    b = make_banner(owner)
    before = _files(media)

    def boom(*_a, **_k):
        raise RuntimeError("down")

    monkeypatch.setattr(svc, "log_activity", boom)
    with pytest.raises(RuntimeError):
        _update(b, owner, image=image_file((1600, 800)))
    with pytest.raises(RuntimeError):
        make_banner(owner)
    with pytest.raises(RuntimeError):
        svc.duplicate_banner(b.pk, actor=owner)
    assert _files(media) == before


def test_publish_sets_the_start(owner):
    b = make_banner(owner, starts_at=timezone.now() - DAY)
    before = timezone.now()
    b = svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at)
    assert b.status == "published" and b.starts_at >= before and b.published_at is not None
    with pytest.raises(BannerStateError):
        svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at)


def test_publish_keeps_a_future_start_and_is_stale_guarded(owner):
    start = timezone.now() + DAY
    b = make_banner(owner, starts_at=start)
    with pytest.raises(StaleBanner):
        svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at - DAY)
    assert svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at).starts_at == start


def test_publish_needs_a_complete_banner(owner):
    b = svc.create_banner(
        actor=owner, data=svc.BannerInput(slot="hero", name="x", cta2_kind="category")
    )
    with pytest.raises(BannerInvalid) as exc:
        svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at)
    assert set(exc.value.errors) == {
        "image", "headline_it", "cta_text_it", "cta_kind", "cta2_text_it", "cta2_ref",
    }  # fmt: skip


def test_publish_refuses_a_past_end(owner):
    b = make_banner(owner, ends_at=timezone.now() - DAY)
    with pytest.raises(BannerInvalid) as exc:
        svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at)
    assert list(exc.value.errors) == ["ends_at"]


def test_live_edit(owner):
    b = make_live(owner)
    for start in (None, b.starts_at.replace(second=0, microsecond=0)):  # as a form posts it
        b = _update(b, owner, headline_it=f"Nuovo {start is None}", starts_at=start)
    assert b.starts_at is not None and b.headline_it == "Nuovo False"
    with pytest.raises(BannerStateError):
        _update(b, owner, starts_at=b.starts_at + DAY)
    with pytest.raises(BannerInvalid) as exc:
        _update(b, owner, ends_at=timezone.now() - timedelta(minutes=5))
    assert list(exc.value.errors) == ["ends_at"]
    with pytest.raises(BannerInvalid) as exc:
        _update(b, owner, headline_it="", cta_kind="")
    assert set(exc.value.errors) == {"headline_it", "cta_kind"}


def test_scheduled_edit_with_a_past_start_starts_now(owner):
    b = make_live(owner, starts_at=timezone.now() + DAY)
    before = timezone.now()
    b = _update(b, owner, starts_at=before - DAY)
    assert before <= b.starts_at <= timezone.now()


def test_ended_banner_is_read_only(owner):
    b = row(starts=-2, ends=-1)
    with pytest.raises(BannerStateError):
        _update(b, owner)


def test_end(owner):
    b = make_live(owner)
    b = svc.end_banner(b.pk, actor=owner)
    assert b.ends_at is not None and banner_rules.display_status(b, timezone.now(), []) == "ended"
    for banner in (b, make_banner(owner), row(starts=1)):
        with pytest.raises(BannerStateError):
            svc.end_banner(banner.pk, actor=owner)


def test_unpublish_only_scheduled(owner):
    b = make_live(owner, starts_at=timezone.now() + DAY)
    assert svc.unpublish_banner(b.pk, actor=owner).status == "draft"
    for banner in (row(), row(starts=-2, ends=-1), make_banner(owner)):
        with pytest.raises(BannerStateError):
            svc.unpublish_banner(banner.pk, actor=owner)


def test_delete_only_draft_or_ended(owner, media, django_capture_on_commit_callbacks):
    for banner in (make_live(owner), make_live(owner, starts_at=timezone.now() + DAY)):
        with pytest.raises(BannerStateError):
            svc.delete_banner(banner.pk, actor=owner)
    Banner.objects.all().delete()
    for p in media.rglob("*.webp"):
        p.unlink()
    draft = make_banner(owner)
    ended = make_live(owner)
    svc.end_banner(ended.pk, actor=owner)
    with django_capture_on_commit_callbacks(execute=True):
        svc.delete_banner(draft.pk, actor=owner)
        svc.delete_banner(ended.pk, actor=owner)
    assert not Banner.objects.exists() and _files(media) == []


def test_duplicate_copies_the_files(owner, media):
    source = make_live(owner, name="x" * 80, image_mobile=image_file((1080, 1350)))
    copy = svc.duplicate_banner(source.pk, actor=owner)
    copy.refresh_from_db()
    assert copy.status == "draft" and copy.starts_at is None and copy.published_at is None
    assert copy.name == ("Copy of " + "x" * 80)[:80]
    assert (copy.headline_it, copy.image_w, copy.image_luma) == (
        source.headline_it,
        source.image_w,
        source.image_luma,
    )
    for field in ("image", "image_small", "image_mobile"):
        assert getattr(copy, field).name != getattr(source, field).name
    assert len(_files(media)) == 6


def test_duplicate_survives_a_lost_file(owner):
    source = make_banner(owner)
    source.image.storage.delete(source.image.name)
    copy = svc.duplicate_banner(source.pk, actor=owner)
    assert not copy.image and copy.image_small


def test_every_write_is_audited_without_texts(owner):
    secret = "Mario Rossi mario@example.test"
    b = make_banner(owner, name=secret, text_it=secret)
    b = _update(b, owner, name=secret, text_it="altro")
    b = svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at)
    svc.end_banner(b.pk, actor=owner)
    scheduled = make_live(owner, starts_at=timezone.now() + DAY)
    svc.unpublish_banner(scheduled.pk, actor=owner)
    copy = svc.duplicate_banner(b.pk, actor=owner)
    svc.delete_banner(copy.pk, actor=owner)
    logs = ActivityLog.objects.filter(action__startswith="content.banner.")
    assert {log.action.rsplit(".", 1)[1] for log in logs} == {
        "created", "updated", "published", "ended", "unpublished", "duplicated", "deleted",
    }  # fmt: skip
    for log in logs:
        assert log.object_type == "content.banner" and log.actor_id == owner.pk
        assert log.data["banner_id"] and log.data["slot"] == "hero"
        assert "Mario" not in json.dumps(log.data)
    assert "text_it" in logs.get(action="content.banner.updated").data["fields"]


def test_duplicate_without_the_files_has_no_image_data(owner):
    source = make_banner(owner, image_mobile=image_file((1080, 1350)))
    for stored in (source.image, source.image_small, source.image_mobile):
        stored.storage.delete(stored.name)
    copy = svc.duplicate_banner(source.pk, actor=owner)
    copy.refresh_from_db()
    assert not copy.image and not copy.image_small and not copy.image_mobile
    assert (copy.image_w, copy.image_h, copy.image_luma) == (None, None, [])
    assert (copy.mobile_w, copy.mobile_h, copy.mobile_luma) == (None, None, [])


def test_a_banner_image_over_16_megapixels_is_refused(owner):
    with pytest.raises(BannerInvalid) as exc:
        make_banner(owner, image=image_file((5000, 4000), 0, mode="L"))  # 20 MP PNG
    assert exc.value.errors["image"] == ["The image has too many pixels."]


def test_a_big_jpeg_phone_photo_is_kept(owner):
    # a JPEG shrinks while it decodes, so it keeps the general cap (owner photos from a phone)
    banner = make_banner(owner, image=image_file((5000, 4000), 90, fmt="JPEG", mode="L"))  # 20 MP
    assert banner.image_w == 5000
    assert banner.image
