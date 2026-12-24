"""The Tax Free record of a counter sale (plan-023). Information only: no price, VAT, ledger or
stock column is ever touched, and no passport or identity data is stored.

Order of work, all inside one transaction (lock order: the Order row, then the actor, then the
record):

    lock_order -> fresh_actor -> store + Delivered -> eligibility (balance under the lock)
    -> time limit (add only) -> clean -> replay? -> live record? -> write -> event -> log

The event and the activity log carry `{record_id, state}` only: a form number is pseudonymous (the
operator can tie it to a passport), so it never goes into a log.

States: Issued -> Validated | Cancelled. Validated and Cancelled are final; only the owner may
correct a final state, and only with a reason (the short choice list, never free text).
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.actors import is_owner
from apps.core.validators import clean_line
from apps.shop import selectors as shop_selectors

from ..emails import portal_order_url
from ..errors import Msg, PermissionDeniedError, StaleOrder, TransitionRefused, ValidationFailed
from ..models import (
    TAX_FREE_OTHER,
    Channel,
    Order,
    OrderStatus,
    TaxFreeReason,
    TaxFreeRecord,
    TaxFreeState,
)
from ..selectors import Balance, balance
from ._common import Actor, add_event, alert_owners, fresh_actor, lock_order, log

STAFF_WINDOW = timedelta(days=7)  # owner question Q1 (accepted default)
NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{3,39}$")
OPERATOR_MAX = 40

S = TaxFreeState
# Moves any staff member or the owner may make; everything else is an owner correction.
NORMAL_MOVES = {(S.ISSUED, S.VALIDATED), (S.ISSUED, S.CANCELLED)}


@dataclass(frozen=True)
class TaxFreeResult:
    record: TaxFreeRecord
    created: bool = True  # False: a replay of the same operator and number returned the old row


def ineligible_reason(order: Order, b: Balance, minimum: Decimal) -> str | None:
    """Why this sale cannot carry a Tax Free record, as a Msg id; None when it can. "Net total"
    is total - credits (R1-1) and the sale must be fully paid. Pure: the caller decides whether
    the balance is read under the order lock."""
    if order.channel != Channel.STORE:
        return gettext_noop(
            "Tax Free is only for counter sales: the goods leave with the traveller."
        )
    if order.status != OrderStatus.DELIVERED:
        return gettext_noop("Tax Free can only be recorded on a delivered sale.")
    if b.amount_due < minimum:
        return gettext_noop("The sale is below the Tax Free minimum.")
    if b.balance > 0:
        return gettext_noop("The sale is not fully paid.")
    return None


def _bad(field: str, text: str) -> ValidationFailed:
    return ValidationFailed(errors={field: [Msg(text)]})


def _clean_number(raw: str) -> str:
    number = (raw or "").strip().upper()
    if not NUMBER_RE.match(number):
        raise _bad(
            "form_number",
            gettext_noop("The form number is 4 to 40 letters, digits or dashes."),
        )
    return number


def _clean_operator(operator: str, other: str) -> tuple[str, str]:
    """The operator must be one of the Settings list or "Other" (then a name is needed)."""
    chosen = " ".join((operator or "").split())
    if chosen.lower() == TAX_FREE_OTHER.lower():
        try:
            name = clean_line(other or "", OPERATOR_MAX)
        except ValidationError:
            raise _bad("operator_other", gettext_noop("This text is too long.")) from None
        if not name:
            raise _bad("operator_other", gettext_noop("Enter the operator's name."))
        if name.lower() == TAX_FREE_OTHER.lower():
            raise _bad("operator_other", gettext_noop("Enter the operator's real name."))
        return TAX_FREE_OTHER, name
    known = {n.lower(): n for n in shop_selectors.get_settings().tax_free_operators}
    if chosen.lower() not in known:
        raise _bad("operator", gettext_noop("Choose an operator from the list."))
    return known[chosen.lower()], ""


def _clean_reason(value: str) -> str:
    if value not in TaxFreeReason.values:
        raise _bad("reason_choice", gettext_noop("Choose one of the listed reasons."))
    return value


def _other_live(order_id: int, record_id: int) -> bool:
    return (
        TaxFreeRecord.objects.filter(order_id=order_id)
        .exclude(pk=record_id)
        .exclude(state=S.CANCELLED)
        .exists()
    )


def _sale_time(order: Order) -> datetime:
    return order.delivered_at or order.created_at


def add_tax_free(
    order: Order | int,
    *,
    actor: Actor,
    operator: str,
    form_number: str,
    operator_other: str = "",
    reason_choice: str = "",
) -> TaxFreeResult:
    """Record that a tax-free form was made for this counter sale. Raises PermissionDeniedError
    (not staff / owner; staff after 7 days; owner after 7 days without a reason),
    TransitionRefused (not a delivered counter sale, below the minimum, not fully paid, or a live
    record exists), ValidationFailed (field errors). The same operator and number again on the
    same order is a success that returns the existing record and writes nothing."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        minimum = shop_selectors.get_settings().tax_free_min
        reason = ineligible_reason(locked, balance(locked), minimum)
        if reason:
            raise TransitionRefused(Msg(reason))
        late = timezone.now() - _sale_time(locked) > STAFF_WINDOW
        if late and not is_owner(who):
            raise PermissionDeniedError(
                Msg(gettext_noop("After 7 days only the owner can add a Tax Free record."))
            )
        name, other = _clean_operator(operator, operator_other)
        number = _clean_number(form_number)
        choice = _clean_reason(reason_choice)
        if late and not choice:
            raise _bad(
                "reason_choice", gettext_noop("Choose a reason: the sale is over 7 days old.")
            )
        live = list(
            TaxFreeRecord.objects.select_for_update()
            .filter(order_id=locked.pk)
            .exclude(state=S.CANCELLED)
        )
        for rec in live:
            same = (
                rec.operator.lower() == name.lower()
                and rec.operator_other.lower() == other.lower()
                and rec.form_number == number
            )
            if same:
                return TaxFreeResult(rec, created=False)
        if live:
            raise TransitionRefused(
                Msg(gettext_noop("This sale already has a Tax Free record. Cancel it first."))
            )
        try:
            with transaction.atomic():  # a savepoint: a clash must not abort the outer transaction
                record = TaxFreeRecord.objects.create(
                    order=locked,
                    operator=name,
                    operator_other=other,
                    form_number=number,
                    reason_choice=choice,
                    created_by=who if getattr(who, "pk", None) else None,
                )
        except IntegrityError as exc:
            text = str(exc)
            if "ord_taxfree_one_live" in text:
                raise TransitionRefused(
                    Msg(gettext_noop("This sale already has a Tax Free record. Cancel it first."))
                ) from None
            if "ord_taxfree_number_unique" in text:
                raise _bad(
                    "form_number",
                    gettext_noop("This form number is already recorded for this operator."),
                ) from None
            raise
        data = {"record_id": record.pk, "state": record.state}
        add_event(locked, "tax_free_added", actor=who, reason=choice, data=data)
        log(who, "order.tax_free_added", locked, data)
        return TaxFreeResult(record)


def set_tax_free_state(
    order: Order | int,
    *,
    actor: Actor,
    to_state: str,
    expected_state: str,
    reason: str = "",
    record_id: int | None = None,
) -> TaxFreeRecord:
    """Move the record (`record_id`, default: the newest of the order) to `to_state`.

    Issued -> Validated or Cancelled: staff or owner. Any other move is an owner correction and
    needs `reason` (a TaxFreeReason value other than ""). `expected_state` is the stale check: the
    state the page showed. A correction back to Issued or Validated is refused while another live
    record exists. Raises PermissionDeniedError, TransitionRefused, StaleOrder, ValidationFailed."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        qs = TaxFreeRecord.objects.select_for_update().filter(order_id=locked.pk)
        record = qs.filter(pk=record_id).first() if record_id else qs.order_by("-pk").first()
        if record is None:
            raise TransitionRefused(Msg(gettext_noop("This sale has no Tax Free record.")))
        if to_state not in S.values:
            raise _bad("to_state", gettext_noop("Choose a valid state."))
        if record.state != expected_state:
            raise StaleOrder(
                Msg(gettext_noop("The Tax Free record changed since you opened this page."))
            )
        if to_state == record.state:
            return record  # a double tap
        choice = _clean_reason(reason)
        if (record.state, to_state) not in NORMAL_MOVES:
            if not is_owner(who):
                raise PermissionDeniedError(
                    Msg(gettext_noop("Only the owner can correct a final Tax Free state."))
                )
            if not choice:
                raise _bad("reason", gettext_noop("Choose a reason for the correction."))
            reopening = to_state != S.CANCELLED and record.state == S.CANCELLED
            if reopening and _other_live(locked.pk, record.pk):
                raise TransitionRefused(
                    Msg(gettext_noop("This sale already has another live Tax Free record."))
                )
        now = timezone.now()
        record.state = to_state
        record.validated_at = now if to_state == S.VALIDATED else None
        record.cancelled_at = now if to_state == S.CANCELLED else None
        fields = ["state", "validated_at", "cancelled_at"]
        if choice:
            record.reason_choice = choice
            fields.append("reason_choice")
        record.save(update_fields=fields)
        data = {"record_id": record.pk, "state": record.state}
        add_event(locked, "tax_free_state", actor=who, reason=choice, data=data)
        log(who, "order.tax_free_state", locked, data)
        return record


def review_on_ledger_change(order: Order) -> None:
    """The `on_ledger_changed` handler (R1-2). A reversal plus a credit can undo a Tax Free sale
    after the record was made. When a store order with a live record no longer meets the
    eligibility rules, write a `tax_free_review` event and alert the owners. It never changes the
    record: the owner decides (cancel, or keep)."""
    if order.channel != Channel.STORE:
        return
    record = TaxFreeRecord.objects.filter(order_id=order.pk).exclude(state=S.CANCELLED).first()
    if record is None:
        return
    minimum = shop_selectors.get_settings().tax_free_min
    if ineligible_reason(order, balance(order), minimum) is None:
        return
    data = {"record_id": record.pk, "state": record.state}
    event = add_event(order, "tax_free_review", data=data)
    alert_owners(
        f"taxfree-review:{order.pk}:{event.pk}",
        "Tax Free record needs a look",
        f"Counter sale {order.number} has a Tax Free record but no longer meets the rules "
        "(a reversal or a credit changed the amount).",
        url=portal_order_url(order),
    )


def live_record(order_id: int) -> TaxFreeRecord | None:
    """The non-cancelled record of the order, else None (no lock: for display)."""
    return TaxFreeRecord.objects.filter(order_id=order_id).exclude(state=S.CANCELLED).first()


__all__ = [
    "STAFF_WINDOW",
    "TaxFreeResult",
    "add_tax_free",
    "ineligible_reason",
    "live_record",
    "review_on_ledger_change",
    "set_tax_free_state",
]
