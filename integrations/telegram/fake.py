from dataclasses import dataclass

from .protocol import TelegramError, Update


@dataclass(frozen=True)
class SentMessage:
    chat_id: int | str
    text: str


class FakeTelegramClient:
    """Records messages; tests queue incoming updates in `incoming`."""

    sent: list[SentMessage] = []
    incoming: list[Update] = []
    fail: bool = False
    offsets: list[int | None] = []

    @classmethod
    def reset(cls) -> None:
        cls.sent = []
        cls.incoming = []
        cls.fail = False
        cls.offsets = []

    def send_message(self, chat_id: int | str, text: str) -> None:
        if type(self).fail:
            raise TelegramError("fake telegram failure")
        type(self).sent.append(SentMessage(chat_id, text))

    def get_updates(self, offset: int | None = None) -> list[Update]:
        if type(self).fail:
            raise TelegramError("fake telegram failure")
        type(self).offsets.append(offset)
        return [u for u in type(self).incoming if offset is None or u.update_id >= offset]
