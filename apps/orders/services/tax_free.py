"""The Tax Free record of a counter sale (plan-023). Information only: no price, VAT, ledger or
stock column is ever touched, and no passport or identity data is stored.

Order of work, all inside one transaction (lock order: the Order row, then the actor, then the
record):

    lock_order -> fresh_actor -> not the actor's own order -> clean operator and number
    -> replay? -> store + Delivered + eligibility (balance under the lock)
    -> time limit (add only) -> reason -> live record? -> number free? -> write -> event -> log

The event and the activity log carry `{record_id, state}` only: a form number is pseudonymous (the
operator can tie it to a passport), so it never goes into a log.

States: Issued -> Validated | Cancelled. Validated and Cancelled are final; only the owner may
correct a final state, and only with a reason (the short choice list, never free text).
"""

import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.actors import is_owner
from apps.core.validators import clean_line
from apps.shop import selectors as shop_selectors

from .. import selectors as order_selectors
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
from ._common import (
    Actor,
    add_event,
    alert_owners,
    forbid_own_order,
    fresh_actor,
    lock_order,
    log,
)

STAFF_WINDOW = timedelta(days=7)  # owner question Q1 (accepted default)
NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{3,39}$")
OPERATOR_MAX = 40

# Why a sale cannot carry a record: machine code -> msgid. The code goes into the review event.
INELIGIBLE = {
    "not_store": gettext_noop(
        "Tax Free is only for counter sales: the goods leave with the traveller."
    ),
    "returned": gettext_noop("Items of this sale were returned."),
    "not_delivered": gettext_noop("Tax Free can only be recorded on a delivered sale."),
    "below_min": gettext_noop("The sale is below the Tax Free minimum."),
    "unpaid": gettext_noop("The sale is not fully paid."),
}

S = TaxFreeState
# Moves any staff member or the owner may make; everything else is an owner correction.
NORMAL_MOVES = {(S.ISSUED, S.VALIDATED), (S.ISSUED, S.CANCELLED)}


@dataclass(frozen=True)
class TaxFreeResult:
    record: TaxFreeRecord
    created: bool = True  # False: a replay of the same operator and number returned the old row


def ineligible_code(order: Order, b: Balance, minimum: Decimal) -> str | None:
    """The `INELIGIBLE` key that applies to this sale; None when it can carry a record. "Net
    total" is total - credits (R1-1): a sale with nothing left due never qualifies, and it must be
    fully paid. Pure: the caller decides whether the balance is read under the order lock."""
    if order.channel != Channel.STORE:
        return "not_store"
    if order.status in (OrderStatus.PARTIALLY_RETURNED, OrderStatus.RETURNED):
        return "returned"  # plan-012: the record itself stays as it is
    if order.status != OrderStatus.DELIVERED:
        return "not_delivered"
    if b.amount_due < minimum or b.amount_due <= 0:
        return "below_min"
    if b.balance > 0:
        return "unpaid"
    return None


def ineligible_reason(order: Order, b: Balance, minimum: Decimal) -> str | None:
    """`ineligible_code` as a Msg id; None when the sale qualifies."""
    code = ineligible_code(order, b, minimum)
    return INELIGIBLE[code] if code else None


def _bad(field: str, text: str) -> ValidationFailed:
    return ValidationFailed(errors={field: [Msg(text)]})


def _clean_number(raw: str) -> str:
    number = (raw or "").strip().upper()
    if not NUMBER_RE.fullmatch(number):
        raise _bad(
            "form_number",
            gettext_noop("The form number is 4 to 40 letters, digits or dashes."),
        )
    return number


def _clean_operator(operator: str, other: str) -> tuple[str, str]:
    """The operator must be one of the Settings list or "Other" (then a name is needed). An
    "Other" name that is a listed operator becomes that operator, so the number rule sees it."""
    chosen = " ".join((operator or "").split())
    known = {n.lower(): n for n in shop_selectors.get_settings().tax_free_operators}
    if chosen.lower() == TAX_FREE_OTHER.lower():
        try:
            name = clean_line(other or "", OPERATOR_MAX)
        except ValidationError:
            raise _bad(
                "operator_other", gettext_noop("Use plain text of up to 40 characters.")
            ) from None
        if not name:
            raise _bad("operator_other", gettext_noop("Enter the operator's name."))
        if name.lower() == TAX_FREE_OTHER.lower():
            raise _bad("operator_other", gettext_noop("Enter the operator's real name."))
        if name.lower() in known:
            return known[name.lower()], ""
        return TAX_FREE_OTHER, name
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


def is_late(order: Order) -> bool:
    """Past the staff window: only the owner can add a record, with a reason."""
    return timezone.now() - (order.delivered_at or order.created_at) > STAFF_WINDOW


def _live_exists() -> TransitionRefused:
    return TransitionRefused(
        Msg(gettext_noop("This sale already has a Tax Free record. Cancel it first."))
    )


def _number_recorded() -> ValidationFailed:
    return _bad(
        "form_number", gettext_noop("This form number is already recorded for this operator.")
    )


def _number_taken(name: str, other: str, number: str, exclude_pk: int | None = None) -> bool:
    """A live record of any order holds this operator and number (the partial UNIQUE, asked first
    so the number does not end up in the database server's error log)."""
    found = TaxFreeRecord.objects.exclude(state=S.CANCELLED).filter(
        operator__iexact=name, operator_other__iexact=other, form_number__iexact=number
    )
    if exclude_pk is not None:
        found = found.exclude(pk=exclude_pk)
    return found.exists()


def _broke(exc: IntegrityError, constraint: str) -> bool:
    diag = getattr(getattr(exc, "__cause__", None), "diag", None)
    found = getattr(diag, "constraint_name", None)
    return found == constraint if found else constraint in str(exc)


def _replayed(order_id: int, name: str, other: str, number: str) -> TaxFreeRecord | None:
    """The live record of this order with the same operator and number."""
    return (
        TaxFreeRecord.objects.select_for_update()
        .filter(
            order_id=order_id,
            operator__iexact=name,
            operator_other__iexact=other,
            form_number=number,
        )
        .exclude(state=S.CANCELLED)
        .first()
    )


def _add_choice(order: Order, who: Actor, reason_choice: str) -> str:
    """Eligibility, the 7-day rule and the reason of a new record; returns the reason choice."""
    minimum = shop_selectors.get_settings().tax_free_min
    refusal = ineligible_reason(order, balance(order), minimum)
    if refusal:
        raise TransitionRefused(Msg(refusal))
    late = is_late(order)
    if late and not is_owner(who):
        raise PermissionDeniedError(
            Msg(gettext_noop("After 7 days only the owner can add a Tax Free record."))
        )
    choice = _clean_reason(reason_choice)
    if late and not choice:
        raise _bad("reason_choice", gettext_noop("Choose a reason: the sale is over 7 days old."))
    return choice


def _insert(
    order: Order, who: Actor, name: str, other: str, number: str, choice: str
) -> TaxFreeRecord:
    if _number_taken(name, other, number):
        raise _number_recorded()
    try:
        with transaction.atomic():  # a savepoint: a clash must not abort the outer transaction
            return TaxFreeRecord.objects.create(
                order=order,
                operator=name,
                operator_other=other,
                form_number=number,
                reason_choice=choice,
                created_by=who if getattr(who, "pk", None) else None,
            )
    except IntegrityError as exc:  # a race: the checks above were passed by two requests
        if _broke(exc, "ord_taxfree_one_live"):
            raise _live_exists() from None
        if _broke(exc, "ord_taxfree_number_unique"):
            raise _number_recorded() from None
        raise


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
    (not staff / owner; the actor's own order; staff after 7 days), TransitionRefused (not a
    delivered counter sale, below the minimum, not fully paid, or a live record exists),
    ValidationFailed (field errors, including a late owner without a reason). The same operator
    and number again on the same order is a success that returns the existing record and writes
    nothing, even if the sale has stopped qualifying since."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        name, other = _clean_operator(operator, operator_other)
        number = _clean_number(form_number)
        existing = _replayed(locked.pk, name, other, number)
        if existing:
            return TaxFreeResult(existing, created=False)
        choice = _add_choice(locked, who, reason_choice)
        if TaxFreeRecord.objects.filter(order_id=locked.pk).exclude(state=S.CANCELLED).exists():
            raise _live_exists()
        record = _insert(locked, who, name, other, number, choice)
        data = {"record_id": record.pk, "state": record.state}
        add_event(locked, "tax_free_added", actor=who, reason=choice, data=data)
        log(who, "order.tax_free_added", locked, data)
        return TaxFreeResult(record)


def _check_reopen(order: Order, record: TaxFreeRecord) -> None:
    """A cancelled record comes back only if it could be added today and its number is free."""
    if _other_live(order.pk, record.pk):
        raise TransitionRefused(
            Msg(gettext_noop("This sale already has another live Tax Free record."))
        )
    minimum = shop_selectors.get_settings().tax_free_min
    refusal = ineligible_reason(order, balance(order), minimum)
    if refusal:
        raise TransitionRefused(Msg(refusal))
    if _number_taken(record.operator, record.operator_other, record.form_number, record.pk):
        raise _number_reused()


def _number_reused() -> ValidationFailed:
    return _bad("form_number", gettext_noop("This form number is now recorded on another sale."))


def _save_state(record: TaxFreeRecord, fields: list[str]) -> None:
    try:
        with transaction.atomic():
            record.save(update_fields=fields)
    except IntegrityError as exc:  # a race with another reopen or add
        if _broke(exc, "ord_taxfree_number_unique"):
            raise _number_reused() from None
        raise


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
    state the page showed; asking for the state the record already has is a quiet no-op (a double
    tap). Reopening a cancelled record is refused while another live record exists, when the sale
    no longer qualifies or when its number is now on another sale. Raises PermissionDeniedError,
    TransitionRefused, StaleOrder, ValidationFailed."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        qs = TaxFreeRecord.objects.select_for_update().filter(order_id=locked.pk)
        record = qs.filter(pk=record_id).first() if record_id else qs.order_by("-pk").first()
        if record is None:
            raise TransitionRefused(Msg(gettext_noop("This sale has no Tax Free record.")))
        if to_state not in S.values:
            raise _bad("to_state", gettext_noop("Choose a valid state."))
        if to_state == record.state:
            return record  # a double tap: the second submit still says the old expected_state
        if record.state != expected_state:
            raise StaleOrder(
                Msg(gettext_noop("The Tax Free record changed since you opened this page."))
            )
        choice = _clean_reason(reason)
        correction = (record.state, to_state) not in NORMAL_MOVES
        if correction:
            if not is_owner(who):
                raise PermissionDeniedError(
                    Msg(gettext_noop("Only the owner can correct a final Tax Free state."))
                )
            if not choice:
                raise _bad("reason", gettext_noop("Choose a reason for the correction."))
            if record.state == S.CANCELLED:
                _check_reopen(locked, record)
        now = timezone.now()
        validated_at = now if to_state == S.VALIDATED else None
        if validated_at and correction:  # keep the time the operator's confirmation was recorded
            validated_at = order_selectors.tax_free_validated_at(locked.pk, record.pk) or now
        record.state = to_state
        record.validated_at = validated_at
        record.cancelled_at = now if to_state == S.CANCELLED else None
        fields = ["state", "validated_at", "cancelled_at"]
        if choice:
            record.reason_choice = choice
            fields.append("reason_choice")
        _save_state(record, fields)
        data = {"record_id": record.pk, "state": record.state}
        add_event(locked, "tax_free_state", actor=who, reason=choice, data=data)
        log(who, "order.tax_free_state", locked, data)
        return record


def review_on_ledger_change(order: Order) -> None:
    """The `on_ledger_changed` handler (R1-2). A reversal plus a credit can undo a Tax Free sale
    after the record was made. When a store order with a live record no longer meets the
    eligibility rules, write a `tax_free_review` event and alert the owners, once per cause until
    the record changes. It never changes the record: the owner decides (cancel, or keep)."""
    if order.channel != Channel.STORE:
        return
    record = TaxFreeRecord.objects.filter(order_id=order.pk).exclude(state=S.CANCELLED).first()
    if record is None:
        return
    minimum = shop_selectors.get_settings().tax_free_min
    code = ineligible_code(order, balance(order), minimum)
    if code is None:
        return
    last = order_selectors.latest_tax_free_event(order.pk, record.pk)
    if last and last.type == "tax_free_review" and last.data.get("why") == code:
        return
    data = {"record_id": record.pk, "state": record.state, "why": code}
    event = add_event(order, "tax_free_review", data=data)
    alert_owners(
        f"taxfree-review:{order.pk}:{record.pk}:{event.pk}",
        "Tax Free record needs a look",
        f"Counter sale {order.number} has a Tax Free record but no longer meets the rules. "
        f"{INELIGIBLE[code]}",
        url=portal_order_url(order),
    )


__all__ = [
    "INELIGIBLE",
    "STAFF_WINDOW",
    "TaxFreeResult",
    "add_tax_free",
    "ineligible_code",
    "ineligible_reason",
    "is_late",
    "review_on_ledger_change",
    "set_tax_free_state",
]
