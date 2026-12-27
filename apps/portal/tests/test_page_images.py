"""`POST /portal/pages/images/` (plan-009 AC14)."""

# ruff: noqa: F403

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.content.page_models import PageImage
from apps.content.services import pages as svc
from apps.content.tests.banner_helpers import image_file

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
URL = "/portal/pages/images/"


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


def upload(content: bytes | None = None, name: str = "photo.png") -> dict:
    content = image_file((1200, 800)).getvalue() if content is None else content
    return {"image": SimpleUploadedFile(name, content)}


def test_201_json(owner_client):
    assert reverse("portal:page_image_upload") == URL
    response = owner_client.post(URL, upload())
    image = PageImage.objects.get()
    assert response.status_code == 201 and response["Cache-Control"] == "no-store"
    assert response.json() == {
        "id": image.pk,
        "url": f"/media/{image.file.name}",
        "width": 1200,
        "height": 800,
    }


@pytest.mark.parametrize("data", [{}, upload(b"<svg/>", "x.svg")], ids=["no file", "svg"])
def test_422_json(owner_client, data):
    response = owner_client.post(URL, data)
    assert response.status_code == 422 and response["Cache-Control"] == "no-store"
    assert list(response.json()) == ["error"] and response.json()["error"]
    assert not PageImage.objects.exists()


def test_an_owner_demoted_mid_request_gets_403(owner_client, owner, monkeypatch):
    real = svc.validate_image_upload

    def demote_then_validate(*args, **kwargs):
        User.objects.filter(pk=owner.pk).update(role=Role.STAFF, is_staff=False)
        real(*args, **kwargs)

    monkeypatch.setattr(svc, "validate_image_upload", demote_then_validate)
    assert owner_client.post(URL, upload()).status_code == 403
    assert not PageImage.objects.exists()


def test_staff_and_customer_are_refused(staff, customer):
    for user in (staff, customer):
        client = Client()
        client.force_login(user)
        assert client.post(URL, upload()).status_code == 403
    assert not PageImage.objects.exists()


def test_anonymous_goes_to_login(client):
    response = client.post(URL, upload())
    assert response.status_code == 302 and "next=/portal/pages/images/" in response["Location"]
    assert not PageImage.objects.exists()


def test_get_is_405(owner_client):
    assert owner_client.get(URL).status_code == 405


def test_csrf_is_enforced(owner):
    client = Client(enforce_csrf_checks=True)
    client.force_login(owner)
    assert client.post(URL, upload()).status_code == 403
    assert not PageImage.objects.exists()
    client.get(reverse("portal:page_new"))  # sets the CSRF cookie
    token = client.cookies["csrftoken"].value
    assert client.post(URL, upload(), headers={"X-CSRFToken": token}).status_code == 201
