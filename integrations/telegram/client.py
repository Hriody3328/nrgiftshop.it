from typing import Any

import requests
from django.conf import settings

from .protocol import TelegramError, TelegramNotConfiguredError, Update

_TIMEOUT = (5, 10)  # connect, read seconds


class TelegramBotClient:
    """Telegram Bot API over HTTPS. The token is never logged or put in an error message."""

    def _call(self, method: str, payload: dict[str, Any]) -> Any:
        token = settings.TELEGRAM_BOT_TOKEN
        if not token:
            raise TelegramNotConfiguredError("TELEGRAM_BOT_TOKEN is not set")
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=_TIMEOUT
            )
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            # requests puts the URL (with the token) in its messages: report the type only.
            raise TelegramError(f"{method} failed: {type(exc).__name__}") from None
        if response.status_code != 200 or not data.get("ok"):
            raise TelegramError(f"{method} failed: HTTP {response.status_code}")
        return data.get("result")

    def send_message(self, chat_id: int | str, text: str) -> None:
        self._call("sendMessage", {"chat_id": chat_id, "text": text})

    def get_updates(self, offset: int | None = None) -> list[Update]:
        if not settings.TELEGRAM_BOT_TOKEN:
            return []  # dev without a bot: nothing to read
        payload: dict[str, Any] = {"timeout": 0, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        updates: list[Update] = []
        for item in self._call("getUpdates", payload) or []:
            message = item.get("message") or {}
            chat = message.get("chat") or {}
            text = message.get("text")
            if chat.get("type") != "private" or not isinstance(text, str):
                # Still advance the offset past it, with an empty text.
                updates.append(Update(item["update_id"], 0, ""))
                continue
            updates.append(Update(item["update_id"], chat["id"], text))
        return updates
