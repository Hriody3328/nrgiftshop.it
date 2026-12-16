"""Login hook: guest orders with the account's verified email join the account (connected in
`OrdersConfig.ready()`). A failure here must never break a login (R23)."""

import logging
from typing import Any

from django.contrib import messages
from django.utils.translation import ngettext

from apps.accounts.models import Role

from .services.linking import link_guest_orders

logger = logging.getLogger(__name__)


def on_user_logged_in(sender: Any, request: Any = None, user: Any = None, **kwargs: Any) -> None:
    if user is None or getattr(user, "role", None) != Role.CUSTOMER:
        return
    try:
        count = link_guest_orders(user)
    except Exception:
        logger.exception("link_guest_orders failed for user#%s", getattr(user, "pk", None))
        return
    if count and request is not None:
        messages.info(
            request,
            ngettext(
                "We added %(count)d earlier order to your account.",
                "We added %(count)d earlier orders to your account.",
                count,
            )
            % {"count": count},
            fail_silently=True,
        )
