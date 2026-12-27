"""The orphan image purge (plan-009 AC14, F5)."""

from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone

from apps.content.page_models import Page, PageImage, SystemKey
from apps.content.tasks import purge_page_images
from apps.core import tick_registry

from .page_helpers import make_custom, system_page, version_row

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


def _image(days: float = 3) -> PageImage:
    image = PageImage(width=8, height=6, created_at=timezone.now() - timedelta(days=days))
    image.file.save("x.webp", ContentFile(b"x"), save=False)
    image.save()
    return image


def _exists(image: PageImage) -> bool:
    return image.file.storage.exists(image.file.name)


def _purge(capture) -> str:
    with capture(execute=True):
        return purge_page_images()


def test_keeps_what_is_used_or_young_and_deletes_the_rest(
    owner, django_capture_on_commit_callbacks
):
    in_draft, in_version, draft_lead, version_lead = (_image() for _ in range(4))
    young, orphan = _image(days=1), _image()
    page = make_custom(owner)
    Page.objects.filter(pk=page.pk).update(draft_image_ids=[in_draft.pk])
    version_row(page, image_ids=[in_version.pk])
    about = system_page(SystemKey.ABOUT)
    Page.objects.filter(pk=about.pk).update(lead_image=draft_lead)
    version_row(about, lead_image=version_lead)

    assert _purge(django_capture_on_commit_callbacks) == "images=1 failed=0"

    kept = {in_draft, in_version, draft_lead, version_lead, young}
    assert set(PageImage.objects.all()) == kept
    assert all(_exists(image) for image in kept) and not _exists(orphan)


def test_one_failing_delete_does_not_stop_the_batch(
    monkeypatch, django_capture_on_commit_callbacks
):
    bad, good = _image(), _image()
    real = PageImage.delete

    def delete(self, *args, **kwargs):
        if self.pk == bad.pk:
            raise RuntimeError("locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(PageImage, "delete", delete)

    assert _purge(django_capture_on_commit_callbacks) == "images=1 failed=1"

    assert list(PageImage.objects.all()) == [bad]
    assert _exists(bad) and not _exists(good)


def test_task_is_registered():
    task = tick_registry.get_task("content.purge_page_images")
    assert task is not None and task.every == timedelta(days=1)
