"""Cash a supplier pays back (plan-021). A refund uses the supplier's credit: it can never be more
than the NET credit (live headers - their live allocations - live refunds). Void only.

Lock order: Supplier (FOR NO KEY UPDATE) first, before the credit is read: every action that lowers
the credit (`place_credit`, `add_refund`, `void_return`, `void_supplier_payment`) holds it, so two
of them cannot spend the same credit. The deferred DB trigger is a last check, not the guard.

Owner only (D3). No amounts in error messages (S2).
"""

from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from ..errors import DuplicateEntryError, ValidationFailed
from ..models import SupplierRefund
from ..selectors.supplier_payments import supplier_credit_with_cost
from ._common import SYSTEM, Actor, fresh_actor, log, require_actor, require_owner
from .credit import lock_supplier
from .pay_state import check_method, check_payment_amount, clean_reference
from .purchases import author_id, check_date, clean_reason

_OWNER_ONLY = gettext_noop("Recording a supplier refund")
_VOID_OWNER_ONLY = gettext_noop("Voiding a supplier refund")
_TOO_MUCH = gettext_noop("This is more than the supplier's credit.")


@dataclass(frozen=True)
class VoidRefundResult:
    refund: SupplierRefund
    voided: bool  # False: it was already voided (nothing changed)


def _replay(entry_key: UUID, actor: Actor, supplier_id: int) -> SupplierRefund | None:
    """S5: a key is found only among the caller's own refunds of this supplier; another user's
    key, or the caller's key used for another supplier, is a 409 that reveals nothing."""
    row = SupplierRefund.objects.filter(entry_key=entry_key).first()
    if row is None:
        return None
    if row.created_by_id != author_id(actor) or row.supplier_id != supplier_id:
        raise DuplicateEntryError(gettext_noop("This entry was already used."))
    return row


def _check_paid_on(value: date_type) -> date_type:
    try:
        return check_date(value)
    except ValidationFailed as exc:  # the rule of a purchase date, shown at its own field
        raise ValidationFailed(errors={"paid_on": exc.errors.get("date", [])}) from exc


def _insert(
    supplier_id: int, who: Actor, entry_key: UUID, **fields: object
) -> SupplierRefund | None:
    """Savepoint insert: None when another request won the UNIQUE(entry_key) race."""
    try:
        with transaction.atomic():
            return SupplierRefund.objects.create(
                supplier_id=supplier_id,
                entry_key=entry_key,
                created_by=None if who is SYSTEM else who,
                **fields,
            )
    except IntegrityError:
        if SupplierRefund.objects.filter(entry_key=entry_key).exists():
            return None
        raise


def add_refund(
    supplier_id: int,
    *,
    actor: Actor | None,
    entry_key: UUID,
    paid_on: date_type,
    method: str,
    amount: Decimal,
    reference: str = "",
) -> tuple[SupplierRefund, bool]:
    """Record cash the supplier paid back: (refund, created). The same key from the same user for
    the same supplier returns the first refund with created=False.

    Raises PermissionDeniedError (not the owner), DuplicateEntryError (another user's key, or
    another supplier), ValidationFailed (bad amount / date / type / reference; `amount` above the
    supplier's net credit: "This is more than the supplier's credit."). Supplier.DoesNotExist for
    a bad supplier id."""
    require_actor(actor)
    require_owner(actor, _OWNER_ONLY)
    if not isinstance(entry_key, UUID):
        raise TypeError("entry_key must be a UUID")
    if (found := _replay(entry_key, actor, supplier_id)) is not None:  # type: ignore[arg-type]
        return found, False
    value = check_payment_amount(amount)
    check_method(method)
    ref = clean_reference(reference)
    _check_paid_on(paid_on)
    with transaction.atomic():
        lock_supplier(supplier_id)  # the Supplier row first: credit is read under it
        who = fresh_actor(actor, owner_only=True, what=_OWNER_ONLY)
        if (found := _replay(entry_key, who, supplier_id)) is not None:
            return found, False
        if value > supplier_credit_with_cost(supplier_id):
            raise ValidationFailed(errors={"amount": [_TOO_MUCH]})
        refund = _insert(
            supplier_id,
            who,
            entry_key,
            paid_on=paid_on,
            method=method,
            amount=value,
            reference=ref,
        )
        if refund is None:  # lost the UNIQUE(entry_key) race
            found = _replay(entry_key, who, supplier_id)
            if found is None:
                raise RuntimeError("entry_key conflict without a row")
            return found, False
        log(
            who,
            "stock.refund_added",
            object_type="stock.supplier",
            object_id=supplier_id,
            data={
                "refund_id": refund.pk,
                "method": method,
                "amount": str(value),
                "paid_on": paid_on.isoformat(),
            },
        )
    return refund, True


def void_refund(refund_id: int, *, actor: Actor | None, reason: str) -> VoidRefundResult:
    """Void a refund as a whole (owner, reason required): its credit comes back. It is always
    allowed (credit only grows). A refund voided before returns voided=False.
    Raises PermissionDeniedError, ValidationFailed (reason), SupplierRefund.DoesNotExist."""
    require_actor(actor)
    require_owner(actor, _VOID_OWNER_ONLY)
    text = clean_reason(reason)
    with transaction.atomic():
        supplier_id = SupplierRefund.objects.values_list("supplier_id", flat=True).get(pk=refund_id)
        lock_supplier(supplier_id)
        refund = SupplierRefund.objects.select_for_update(no_key=True, of=("self",)).get(
            pk=refund_id
        )
        who = fresh_actor(actor, owner_only=True, what=_VOID_OWNER_ONLY)
        if refund.voided_at is not None:
            return VoidRefundResult(refund, False)
        now = timezone.now()
        SupplierRefund.objects.filter(pk=refund.pk).update(
            voided_at=now, voided_by=who, void_reason=text
        )
        refund.voided_at, refund.voided_by, refund.void_reason = now, who, text
        log(
            who,
            "stock.refund_voided",
            object_type="stock.supplier",
            object_id=supplier_id,
            data={"refund_id": refund.pk, "amount": str(refund.amount)},
        )
    return VoidRefundResult(refund, True)
