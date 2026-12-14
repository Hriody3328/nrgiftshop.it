import pytest
from django.db import connection

from apps.shop.models import ShopSettings
from integrations.mail.fake import FakeMailClient


@pytest.fixture(autouse=True)
def fakes():
    FakeMailClient.reset()
    yield
    FakeMailClient.reset()


@pytest.fixture
def shop_email(db):
    ShopSettings.objects.filter(pk=1).update(email="shop@example.test")
    return "shop@example.test"


@pytest.fixture
def valid_data():
    return {
        "name": "Mario Rossi",
        "email": "mario@example.test",
        "phone": "+39 055 123456",
        "message": "Vorrei informazioni su una box regalo.",
        "language": "it",
        "ip_key": "k" * 64,
        "privacy_version": "contact-test",
    }


@pytest.fixture
def db_connection():
    return connection
