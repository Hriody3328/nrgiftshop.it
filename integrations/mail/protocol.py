from typing import Protocol


class MailError(Exception):
    """The message could not be handed to the mail server."""


class MailClient(Protocol):
    def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None:
        """Send one message. Raise MailError on failure."""
        ...
