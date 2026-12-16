"""`{% wish_owner %}`: a per-user marker so wishlist.js knows whose list is in the browser."""

from django import template
from django.utils.crypto import salted_hmac

from apps.accounts.models import Role

register = template.Library()


@register.simple_tag(takes_context=True)
def wish_owner(context: template.Context) -> str:
    """16 hex chars derived from the customer id and SECRET_KEY; "" for guests and staff."""
    request = context.get("request")
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or getattr(user, "role", None) != Role.CUSTOMER:
        return ""
    return salted_hmac("nr.wishlist.owner", f"wish:{user.pk}", algorithm="sha256").hexdigest()[:16]
