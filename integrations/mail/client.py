from django.core.mail import EmailMultiAlternatives

from .protocol import MailError


class DjangoMailClient:
    """Real client: Django mail with the `default` mailer from settings.MAILERS."""

    def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None:
        message = EmailMultiAlternatives(subject=subject, body=text, to=[to])
        if html:
            message.attach_alternative(html, "text/html")
        try:
            message.send()
        except Exception as exc:  # smtplib / OSError: keep the address out of the message
            raise MailError(f"mail send failed: {type(exc).__name__}") from None
