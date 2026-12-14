"""plan-005's own handlers of the order hooks (registered in `OrdersConfig.ready()`)."""

from apps.accounts.models import User
from apps.accounts.services import grant_verified, revoke_verified

from ..models import Order
from ..selectors import balance


def grant_verified_on_delivery(order: Order) -> None:
    """O15: a delivered order makes its customer Verified only when REAL money was paid
    (PayPal or staff money, not credits)."""
    if order.user_id is None or balance(order).paid <= 0:
        return
    user = User.objects.filter(pk=order.user_id).first()
    if user is not None:
        grant_verified(user, "delivery")


def revoke_verified_on_reversal(order: Order) -> None:
    """O15: a reversal or chargeback on any order takes Verified away."""
    if order.user_id is None:
        return
    user = User.objects.filter(pk=order.user_id).first()
    if user is not None:
        revoke_verified(user, "payment reversal")
