from dataclasses import dataclass
from typing import Protocol


class TelegramError(Exception):
    """A Telegram call failed (the message never contains the bot token)."""


class TelegramNotConfiguredError(TelegramError):
    """No bot token set (typical in dev)."""


@dataclass(frozen=True)
class Update:
    update_id: int
    chat_id: int
    text: str


class TelegramClient(Protocol):
    def send_message(self, chat_id: int | str, text: str) -> None:
        """Send a plain-text message. Raise TelegramError on failure."""
        ...

    def get_updates(self, offset: int | None = None) -> list[Update]:
        """Private-chat text messages newer than `offset` (no long polling)."""
        ...
