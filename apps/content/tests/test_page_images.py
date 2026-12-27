"""`upload_page_image` (plan-009 AC14)."""

import io
import re
from datetime import timedelta

import pytest
from django.utils import timezone
from PIL import Image

from apps.audit.models import ActivityLog
from apps.content import banner_rules
from apps.content.errors import NotOwner, PageInvalid
from apps.content.page_models import PageImage
from apps.content.services import pages as svc
from apps.content.tasks import purge_page_images

from .banner_helpers import image_file
from .page_helpers import page_input, system_page

pytestmark = pytest.mark.django_db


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
    return [p for p in media.rglob("*") if p.is_file()]


def _purge_aged(image, capture) -> None:
    PageImage.objects.filter(pk=image.pk).update(created_at=timezone.now() - timedelta(days=3))
    with capture(execute=True):
        purge_page_images()
    assert not PageImage.objects.exists()


def _refused(owner, file) -> str:
    with pytest.raises(PageInvalid) as exc:
        svc.upload_page_image(actor=owner, file=file)
    assert not PageImage.objects.exists()
    return exc.value.errors["image"][0]


def test_stores_a_webp_with_the_stored_size(owner, media):
    image = svc.upload_page_image(actor=owner, file=image_file((3200, 1600), fmt="JPEG"))
    image.refresh_from_db()
    assert re.fullmatch(r"pages/[0-9a-f]{32}\.webp", image.file.name)
    assert (image.width, image.height, image.created_by) == (1600, 800, owner)
    with Image.open(image.file.path) as stored:
        assert stored.format == "WEBP" and stored.size == (1600, 800)
    assert len(_files(media)) == 1
    log = ActivityLog.objects.get(action="content.page.image_uploaded")
    assert log.data == {"image_id": image.pk} and log.actor_id == owner.pk


def test_a_small_image_is_not_enlarged(owner):
    image = svc.upload_page_image(actor=owner, file=image_file((40, 30)))
    assert (image.width, image.height) == (40, 30)


def test_rollback_removes_the_file(owner, media, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("audit down")

    monkeypatch.setattr(svc, "log_activity", boom)
    with pytest.raises(RuntimeError):
        svc.upload_page_image(actor=owner, file=image_file((40, 30)))
    assert not PageImage.objects.exists() and not _files(media)


def test_staff_is_refused(make_user, media):
    staff = make_user("staff@example.test", "staff")
    with pytest.raises(NotOwner):
        svc.upload_page_image(actor=staff, file=image_file((40, 30)))
    assert not PageImage.objects.exists() and not _files(media)


@pytest.mark.parametrize(
    "content", [b'<svg xmlns="http://www.w3.org/2000/svg"/>', b"\x89PNG\r\n\x1a\nbroken", b""]
)
def test_not_an_image_is_refused(owner, media, content):
    assert _refused(owner, io.BytesIO(content))
    assert not _files(media)


def test_too_big_a_file_is_refused(owner, settings):
    settings.PRODUCT_IMAGE_MAX_BYTES = 100
    assert "too large" in _refused(owner, image_file((400, 300)))


def test_too_many_pixels_is_refused(owner, settings):
    settings.IMAGE_MAX_PIXELS = 1000
    assert "too many pixels" in _refused(owner, image_file((40, 30), fmt="JPEG"))


def test_full_decode_formats_have_the_lower_cap(owner, monkeypatch):
    monkeypatch.setattr(banner_rules, "BANNER_MAX_PIXELS", 1000)
    assert "too many pixels" in _refused(owner, image_file((40, 30)))
    assert svc.upload_page_image(actor=owner, file=image_file((40, 30), fmt="JPEG")).pk


def test_a_purged_unsaved_body_image_is_dropped_with_a_warning(
    owner, django_capture_on_commit_callbacks
):
    """An upload older than 2 days that no saved draft holds is purged; the next save says so."""
    image = svc.upload_page_image(actor=owner, file=image_file((40, 30)))
    body = f'<p>Testo</p><p><img src="{image.file.url}" alt="x"></p>'
    _purge_aged(image, django_capture_on_commit_callbacks)

    saved = svc.create_custom_page(actor=owner, data=page_input(slug="news", body_it=body))

    assert "<img" not in saved.page.body_it
    assert any(w.startswith("A picture was removed") for w in saved.warnings)


def test_a_purged_unsaved_lead_image_refuses_the_save(owner, django_capture_on_commit_callbacks):
    image = svc.upload_page_image(actor=owner, file=image_file((40, 30)))
    lead_id = image.pk
    _purge_aged(image, django_capture_on_commit_callbacks)
    page = system_page("about")

    with pytest.raises(PageInvalid) as exc:
        svc.save_draft(
            page.pk, actor=owner, loaded_at=page.updated_at, data=page_input(lead_image_id=lead_id)
        )

    assert exc.value.errors["lead_image_id"]
