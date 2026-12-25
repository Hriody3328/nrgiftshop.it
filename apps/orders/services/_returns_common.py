"""Helpers shared by the return services (plan-012): the return lock, its events and its log.

Lock order of every return writer: the Order row (`lock_order`), then the CustomerReturn row
(`lock_return`), then its lines, its refund parts, the order's payment rows, stock. Events and
logs carry ids, the number, counts and reason codes, never a note or other free text.
"""

from typing import Any

from ..errors import ReturnNotFound
from ..models import CustomerReturn, Order, OrderEvent
from ._common import Actor, add_event, log


def return_order_id(return_id: int) -> int:
    """The order of a return, read without a lock (a return never changes its order), so the
    Order row can be locked first. Raises ReturnNotFound."""
    found = CustomerReturn.objects.filter(pk=return_id).values_list("order_id", flat=True).first()
    if found is None:
        raise ReturnNotFound()
    return found


def lock_return(locked: Order, return_id: int) -> CustomerReturn:
    """The CustomerReturn row FOR UPDATE (lock-order step 2). `locked` is the locked order of
    the return. Raises ReturnNotFound."""
    ret = (
        CustomerReturn.objects.select_for_update(of=("self",))
        .filter(pk=return_id, order_id=locked.pk)
        .first()
    )
    if ret is None:
        raise ReturnNotFound()
    return ret


def return_data(ret: CustomerReturn, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"return_id": ret.pk, "number": ret.number, **(data or {})}


def return_event(
    order: Order,
    ret: CustomerReturn,
    type: str,
    *,
    actor: Actor | None,
    data: dict[str, Any] | None = None,
) -> OrderEvent:
    """One timeline row of the order, tagged with the return. It also queues the customer mail
    (the `on_event` hook), so call it after the row is saved."""
    return add_event(order, type, actor=actor, data=return_data(ret, data))


def return_log(
    actor: Actor | None,
    action: str,
    order: Order,
    ret: CustomerReturn,
    data: dict[str, Any] | None = None,
) -> None:
    log(actor, action, order, return_data(ret, data))
