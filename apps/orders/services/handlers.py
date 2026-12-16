"""plan-005's own handlers of the order hooks (registered in `OrdersConfig.ready()`)."""

from apps.accounts.models import User
from apps.accounts.services import grant_verified
from apps.core.privacy import ERASED_DOMAIN
from apps.notify.models import Channel
from apps.notify.services import notify

from .. import emails
from ..models import Order
from ..selectors import balance
from .review import revoke_verified_or_flag


def grant_for_delivered_order(order: Order) -> bool:
    """O15: a delivered order makes its customer Verified only when REAL money was paid
    (PayPal or staff money, not credits). Queues the one-time `customer_verified` mail in the
    caller's transaction when the flag really changed (F20). True when it changed."""
    if order.user_id is None or balance(order).paid <= 0:
        return False
    user = User.objects.filter(pk=order.user_id).first()
    if user is None or not grant_verified(user, "delivery"):
        return False
    if user.email and not user.email.lower().endswith(ERASED_DOMAIN):
        notify(
            template="customer_verified",
            channel=Channel.EMAIL,
            user=user,
            context={"name": user.full_name, "account_url": emails.account_url(user.language)},
            language=user.language,
            dedupe_key=f"customer-verified-{user.pk}",
        )
    return True


def grant_verified_on_delivery(order: Order) -> None:
    """The `on_delivered` hook handler."""
    grant_for_delivered_order(order)


def revoke_verified_on_reversal(order: Order) -> None:
    """O15: a reversal or chargeback takes Verified away (rules and the one M1 exception in
    `review.revoke_verified_or_flag`)."""
    revoke_verified_or_flag(order, "payment reversal")
