from django.conf import settings
from django.utils.module_loading import import_string

from .protocol import MailClient, MailError

__all__ = ["MailClient", "MailError", "get_mail_client"]


def get_mail_client() -> MailClient:
    """Client chosen by settings.MAIL_CLIENT, so tests can swap in the fake."""
    client: MailClient = import_string(settings.MAIL_CLIENT)()
    return client
