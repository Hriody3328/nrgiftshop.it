import pytest

from integrations.mail.fake import FakeMailClient
from integrations.telegram.fake import FakeTelegramClient


@pytest.fixture(autouse=True)
def fakes():
    FakeMailClient.reset()
    FakeTelegramClient.reset()
    yield
    FakeMailClient.reset()
    FakeTelegramClient.reset()


@pytest.fixture
def linked_user(make_user):
    from apps.notify.models import TelegramLink

    user = make_user("staffer@example.it", "staff")
    TelegramLink.objects.create(user=user, chat_id=4242, active=True)
    return user
