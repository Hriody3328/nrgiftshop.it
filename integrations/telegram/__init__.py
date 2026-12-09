from django.conf import settings
from django.utils.module_loading import import_string

from .protocol import TelegramClient, TelegramError, TelegramNotConfiguredError, Update

__all__ = [
    "TelegramClient",
    "TelegramError",
    "TelegramNotConfiguredError",
    "Update",
    "get_telegram_client",
]


def get_telegram_client() -> TelegramClient:
    """Client chosen by settings.TELEGRAM_CLIENT, so tests can swap in the fake."""
    client: TelegramClient = import_string(settings.TELEGRAM_CLIENT)()
    return client
