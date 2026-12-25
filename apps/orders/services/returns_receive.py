"""Receive and check an approved return (plan-012 AC4): the goods go back to stock or into the
damaged list, and the value of what came back is frozen. No money moves here.

    lock_order -> lock_return -> fresh_actor -> not the actor's own order -> the lines
    -> stock_for (one call) -> take_back -> write -> event -> log -> alert

Staff and the owner may receive. A repeat on a return that was already received writes nothing.
"""

from collections.abc import Mapping
from decimal import Decimal
from uuid import uuid5

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.stock import errors as stock_errors
from apps.stock.services.customer_returns import BackPart, take_back

from .. import pricing
from ..emails import portal_return_url
from ..errors import Msg, StaleOrder, TransitionRefused, ValidationFailed
from ..models import CustomerReturn, CustomerReturnLine, Order, ReturnStatus
from ._common import Actor, alert_owners, forbid_own_order, fresh_actor, lock_order, stock_for
from ._returns_common import lock_return, return_event, return_log, return_order_id
from .returns import NOTE_MAX, clean_text

ZERO = Decimal("0.00")
_RECEIVED = (
    ReturnStatus.RECEIVED,
    ReturnStatus.REFUNDING,
    ReturnStatus.REFUNDED,
    ReturnStatus.CLOSED,
)


def _bad(field: str, text: str) -> ValidationFailed:
    return ValidationFailed(errors={field: [Msg(text)]})


def _check_counts(
    lines: list[CustomerReturnLine], counts: Mapping[int, tuple[int, int]]
) -> dict[int, tuple[int, int]]:
    """Every line of the return needs (restock, damaged), both 0 or more and together no more
    than was asked; at least one unit in all."""
    if set(counts) - {ln.pk for ln in lines}:
        raise _bad("lines", gettext_noop("This product is not on this return."))
    out: dict[int, tuple[int, int]] = {}
    for ln in lines:
        pair = counts.get(ln.pk)
        if (
            pair is None
            or not all(isinstance(n, int) and n >= 0 for n in pair)
            or sum(pair) > ln.qty
        ):
            raise _bad(
                f"lines.{ln.pk}.qty",
                gettext_noop("Enter quantities from 0 up to what was asked."),
            )
        out[ln.pk] = (pair[0], pair[1])
    if not any(sum(pair) for pair in out.values()):
        raise _bad("lines", gettext_noop("Nothing was received: reject the return instead."))
    return out


def _value_lines(
    ret: CustomerReturn,
    lines: list[CustomerReturnLine],
    counts: Mapping[int, tuple[int, int]],
) -> Decimal:
    """Set the receive columns of every line (not saved) and return their total value. A line's
    units are numbered in the order they come back, over all returns of the order line."""
    before = dict(
        CustomerReturnLine.objects.filter(
            order_line_id__in=[ln.order_line_id for ln in lines], qty_restock__isnull=False
        )
        .exclude(customer_return_id=ret.pk)
        .exclude(customer_return__status=ReturnStatus.REJECTED)
        .order_by()
        .values("order_line_id")
        .annotate(n=Sum(F("qty_restock") + F("qty_damaged")))
        .values_list("order_line_id", "n")
    )
    total = ZERO
    for ln in lines:
        ln.qty_restock, ln.qty_damaged = counts[ln.pk]
        units = ln.qty_restock + ln.qty_damaged
        ln.first_unit = before.get(ln.order_line_id, 0) + 1 if units else None
        ln.value = (
            pricing.units_value(ln.order_line, before.get(ln.order_line_id, 0) + 1, units)
            if units
            else ZERO
        )
        total += ln.value
    return total


def _to_stock(
    locked: Order,
    ret: CustomerReturn,
    lines: list[CustomerReturnLine],
    counts: Mapping[int, tuple[int, int]],
    who: Actor,
) -> None:
    """`take_back`, with every stock error turned into an orders error."""
    parts = [
        BackPart(ln.order_line_id, ln.pk, ln.variant_id, *counts[ln.pk])
        for ln in lines
        if sum(counts[ln.pk])
    ]
    try:
        stocks = stock_for(locked)
        # the note goes to append-only rows: the return number only, never free text
        take_back(stocks, parts, user=who, batch=uuid5(ret.entry_key, "receive"), note=ret.number)
    except stock_errors.ShortStockError:
        raise StaleOrder(Msg(gettext_noop("This changed meanwhile: open it again."))) from None
    except stock_errors.LockedError:
        raise TransitionRefused(
            Msg(gettext_noop("That stock batch was voided: mark it damaged."))
        ) from None
    except stock_errors.ValidationFailed:
        raise TransitionRefused(
            Msg(gettext_noop("These units can no longer go back into stock."))
        ) from None


def receive_return(
    return_id: int,
    *,
    actor: Actor | None,
    counts: Mapping[int, tuple[int, int]],
    note: str = "",
    expected_status: str = "approved",
) -> CustomerReturn:
    """approved -> received. `counts` maps every return line id to (back to stock, damaged); units
    not listed there as either drop out of the return. `note` is added to the staff note.

    Raises ValidationFailed (`note`, `lines`, `lines.<return line id>.qty`), ReturnNotFound,
    PermissionDeniedError (not staff / owner, own order), StaleOrder, TransitionRefused (wrong
    status; a voided stock batch)."""
    text = clean_text(note, NOTE_MAX, "note")
    with transaction.atomic():
        order = lock_order(return_order_id(return_id))
        ret = lock_return(order, return_id)
        who = fresh_actor(actor)
        forbid_own_order(order, who)
        if ret.status in _RECEIVED:
            return ret
        if ret.status != expected_status:
            raise StaleOrder(Msg(gettext_noop("This changed meanwhile: open it again.")))
        if ret.status != ReturnStatus.APPROVED:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        lines = list(
            CustomerReturnLine.objects.select_for_update(of=("self",))
            .filter(customer_return_id=ret.pk)
            .select_related("order_line")
            .order_by("position", "id")
        )
        wanted = _check_counts(lines, counts)
        total = _value_lines(ret, lines, wanted)
        _to_stock(order, ret, lines, wanted, who)
        # the lines first: they may change only while the return is approved
        CustomerReturnLine.objects.bulk_update(
            lines, ["qty_restock", "qty_damaged", "first_unit", "value"]
        )
        if text:
            ret.staff_note = " | ".join(t for t in (ret.staff_note, text) if t)[:NOTE_MAX]
        ret.status = ReturnStatus.RECEIVED
        ret.goods_value = total
        ret.received_at = timezone.now()
        ret.received_by = who
        ret.save(
            update_fields=["status", "staff_note", "goods_value", "received_at", "received_by"]
        )
        back = sum(r for r, _ in wanted.values())
        damaged = sum(d for _, d in wanted.values())
        data = {"back": back, "damaged": damaged}
        return_event(order, ret, "return_received", actor=who, data=data)
        return_log(who, "order.return_received", order, ret, data)
        alert_owners(
            f"return-ready:{ret.pk}",
            "Return ready to refund",
            f"Return {ret.number} for order {order.number} was received and checked.",
            url=portal_return_url(ret.number),
        )
    return ret


__all__ = ["receive_return"]
