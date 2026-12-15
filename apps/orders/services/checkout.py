"""`submit_checkout`: place the order and empty the cart in ONE transaction. A refusal (price,
stock, limit, option, key) rolls both back, so the cart is only cleared when the order stands."""

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.orders.models import Order

from ..cart import checkout_keys
from ..errors import CheckoutKeyUsed, Msg
from ..models import Cart, CartItem
from .placement import Placed, PlaceOrderInput, place_order


def _send_placed(order: Order, raw_token: str) -> None:
    """Queue the customer mail and the shop alert (inside the transaction: a rollback sends
    nothing). One indirection so tests can replace it."""
    from apps.orders import emails

    emails.order_placed(order, raw_token)
    emails.new_order_alert(order)


def _remove_ordered(cart: Cart, inp: PlaceOrderInput) -> None:
    """Take the ordered quantities out of the cart (under the cart lock). A line, or units, added
    in another tab after the view read the cart stay in it."""
    Cart.objects.select_for_update().get(pk=cart.pk)
    ordered: dict[int, int] = {}
    for item in inp.items:
        ordered[item.variant_id] = ordered.get(item.variant_id, 0) + item.qty
    for line in CartItem.objects.filter(cart=cart, variant_id__in=ordered):
        left = line.qty - ordered[line.variant_id]
        if left > 0:
            CartItem.objects.filter(pk=line.pk).update(qty=left)
        else:
            line.delete()
    Cart.objects.filter(pk=cart.pk).update(updated_at=timezone.now())


def submit_checkout(inp: PlaceOrderInput, *, cart: Cart) -> Placed:
    """The key must have been issued to this account / session (else `CheckoutKeyUsed`, 409).
    A replay of the same key returns the first order, leaves the cart alone and sends nothing."""
    own = checkout_keys.binding_for(
        inp.user.pk if inp.user is not None else None, inp.placed_session_hash or None
    )
    if not checkout_keys.is_valid(inp.checkout_key, own):
        if inp.user is not None and inp.placed_session_hash:
            guest = checkout_keys.binding_for(None, inp.placed_session_hash)
            if checkout_keys.is_valid(inp.checkout_key, guest):  # logged in since the page loaded
                raise CheckoutKeyUsed(
                    Msg(
                        gettext_noop(
                            "Your session changed. Please check your order and confirm again."
                        )
                    )
                )
        raise CheckoutKeyUsed(Msg(gettext_noop("This form was already used. Reload the page.")))
    with transaction.atomic():
        placed = place_order(inp)
        if placed.replayed:
            return placed
        _remove_ordered(cart, inp)
        if inp.payment_option == "C" and placed.raw_token:
            _send_placed(placed.order, placed.raw_token)
        return placed
