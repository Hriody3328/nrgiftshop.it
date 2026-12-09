from dataclasses import dataclass

from .protocol import MailError


@dataclass(frozen=True)
class SentMail:
    to: str
    subject: str
    text: str
    html: str | None


class FakeMailClient:
    """Records messages in a class-level list so tests can read them from any instance."""

    sent: list[SentMail] = []
    fail: bool = False

    @classmethod
    def reset(cls) -> None:
        cls.sent = []
        cls.fail = False

    def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None:
        if type(self).fail:
            raise MailError("fake mail failure")
        type(self).sent.append(SentMail(to, subject, text, html))
