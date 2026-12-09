import pytest

from apps.core import tick_registry
from integrations.mail.fake import FakeMailClient
from integrations.telegram.fake import FakeTelegramClient


@pytest.fixture(autouse=True)
def isolated(settings):
    """Empty task registry (restored after) and clean fake adapters."""
    saved = dict(tick_registry._tasks)
    provider = tick_registry._owner_chat_provider
    tick_registry._tasks.clear()
    tick_registry.set_owner_chat_provider(None)
    FakeMailClient.reset()
    FakeTelegramClient.reset()
    yield
    tick_registry._tasks.clear()
    tick_registry._tasks.update(saved)
    tick_registry.set_owner_chat_provider(provider)
