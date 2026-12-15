"""The public "resend my link" action (O11): one transaction, one generic answer."""

from django.db import transaction

from .. import emails
from ..models import Order
from . import access


def request_link(number: str, email: str) -> None:
    """Rotate the token and queue the `order_link` mail when number and email match; do nothing
    otherwise. Always returns None, so the caller gives the same reply in every case."""
    with transaction.atomic():
        raw = access.resend_link(number, email)
        if raw is None:
            return
        order = Order.objects.get(number=(number or "").strip())
        emails.order_link(order, raw)
