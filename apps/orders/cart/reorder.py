"""Reorder (plan-007 F13): put a past order's items in the account cart at CURRENT prices.

Each line goes through `services.add_item`, so the live price, stock and per-line limits apply.
Items that cannot be sold now are skipped; gift notes are never copied (gift wrap is).
"""

from dataclasses import dataclass

from django.utils.translation import get_language

from apps.stock.errors import ShortStockError

from ..errors import OrderError, QuoteRefused, TransitionRefused, ValidationFailed
from ..gate import cart_enabled
from ..models import Cart, Order, OrderLine
from ..models_cart import MAX_CART_QTY
from ..services.cancel_request import OrderNotFound
from . import services


@dataclass(frozen=True)
class ReorderResult:
    added: tuple[str, ...]  # names now in the cart
    skipped: tuple[str, ...]  # unavailable, sold out, or the cart was full
    capped: tuple[str, ...]  # added with fewer units than ordered
    cart_full: bool = False


def _name(line: OrderLine) -> str:
    en = (get_language() or "it").startswith("en")
    name = (line.product_name_en if en else "") or line.product_name_it
    label = (line.variant_label_en if en else "") or line.variant_label_it
    return f"{name} ({label})" if label else name


def reorder_into_cart(*, order: Order, user: object) -> ReorderResult:
    """Owner only (`OrderNotFound` otherwise); needs the cart switch (`TransitionRefused`)."""
    user_id = getattr(user, "pk", None)
    if user_id is None or order.user_id != user_id:
        raise OrderNotFound("No such order.")
    if not cart_enabled():
        raise TransitionRefused("The cart is not open.")
    cart = Cart.objects.get_or_create(user_id=user_id)[0]
    added: list[str] = []
    skipped: list[str] = []
    capped: list[str] = []
    full = False
    lines = list(OrderLine.objects.filter(order_id=order.pk).order_by("position", "id"))
    for i, line in enumerate(lines):
        name = _name(line)
        qty = min(line.qty, MAX_CART_QTY)
        try:
            result = services.add_item(cart, line.variant_id, qty, gift_wrap=line.gift_wrap)
        except (QuoteRefused, ShortStockError):
            skipped.append(name)
            continue
        except ValidationFailed as exc:
            if "cart" not in exc.errors:
                skipped.append(name)
                continue
            full = True  # cart full: stop, the rest is skipped
            skipped.extend(_name(rest) for rest in lines[i:])
            break
        except OrderError:
            skipped.append(name)
            continue
        added.append(name)
        if result.capped_to is not None or qty < line.qty:
            capped.append(name)
    return ReorderResult(tuple(added), tuple(skipped), tuple(capped), cart_full=full)
