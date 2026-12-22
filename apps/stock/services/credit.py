"""Supplier credit made and used by purchase changes (plan-020).

Credit is the unplaced part of a live `SupplierPayment` header; it is derived, never stored. This
module holds the three moves a purchase change makes on it, all inside the caller's transaction and
under the caller's Purchase row lock:

- `place_credit`: a NEW purchase takes the supplier's credit (receive). It *consumes* credit, so
  the caller holds `lock_supplier` first (step 1 of the global lock order).
- `void_purchase_payments`: a purchase void. Its allocations go back to credit; its single payments
  become "overpaid" credit headers. Credit only grows: no Supplier lock.
- `release_excess`: a purchase whose payable fell below what was paid (an edit, or the one-time
  `convert_overpaid` command). It trims allocations first, then converts single payments. Credit
  only grows: no Supplier lock.

Every Supplier lock is `no_key`: `update_purchase` takes FOR KEY SHARE on the supplier at commit
(its FK check) and a plain FOR UPDATE would deadlock with it. Error messages carry no amount (S2).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import Role, User

from .. import rules
from ..errors import ValidationFailed
from ..models import Purchase, PurchasePayment, Supplier, SupplierPayment, SupplierPayOrigin
from ..selectors.supplier_payments import credit_parts_with_cost, supplier_credit_with_cost
from ._common import SYSTEM, Actor
from .pay_state import MAX_PAYMENTS, insert_payment, money_state

_ZERO = Decimal("0.00")

# a void reason shows on the purchase page, which staff see: it never mentions credit (D3)
_LOWERED = "Purchase total lowered"
TOO_MANY_PAYMENTS = gettext_noop("This purchase has too many payments to lower its total.")


def lock_supplier(supplier_id: int) -> Supplier:
    """Step 1 of the lock order: the Supplier row, FOR NO KEY UPDATE (Supplier.DoesNotExist)."""
    return Supplier.objects.select_for_update(no_key=True, of=("self",)).get(pk=supplier_id)


def _author(who: Actor) -> User | None:
    return None if who is SYSTEM else who  # type: ignore[return-value]


def _stamp(who: Actor) -> User:
    """The user a void is stamped with (`voided_by` is required): the actor, or for SYSTEM (the
    one-time command) the first active owner."""
    if who is not SYSTEM:
        return who  # type: ignore[return-value]
    owner = User.objects.filter(role=Role.OWNER, is_active=True).order_by("pk").first()
    if owner is None:
        raise RuntimeError("No active owner to stamp a void with")
    return owner


def _credit_header(
    purchase: Purchase, row: PurchasePayment, amount: Decimal, *, who: Actor
) -> SupplierPayment:
    """Credit made from (part of) a purchase payment: same date, type and reference."""
    if purchase.supplier_id is None:
        raise RuntimeError("Credit needs a supplier")
    return SupplierPayment.objects.create(
        supplier_id=purchase.supplier_id,
        paid_on=row.paid_on,
        method=row.method,
        amount=amount,
        reference=row.reference,
        origin=SupplierPayOrigin.OVERPAID,
        source_purchase=purchase,
        entry_key=uuid4(),
        created_by=_author(who),
    )


def _void_row(row: PurchasePayment, *, who: Actor, now: datetime, reason: str) -> None:
    PurchasePayment.objects.filter(pk=row.pk).update(
        voided_at=now, voided_by=_stamp(who), void_reason=reason
    )


# ---- receive: a new purchase takes the supplier's credit ---------------------------------------


def place_credit(purchase: Purchase, *, who: Actor) -> Decimal:
    """Place the supplier's credit on a purchase just written (lines in), oldest supplier payment
    first, up to its payable and up to the supplier's NET credit (plan-021: live refunds already
    took cash back out of it). Each allocation copies its header's date, type and reference. At
    MAX_PAYMENTS placing stops. The caller holds `lock_supplier(purchase.supplier_id)`. Returns
    the amount placed."""
    if purchase.supplier_id is None:
        return _ZERO
    payable, paid = money_state(purchase.pk)
    left = rules.due(payable, paid)
    if left <= 0:
        return _ZERO
    parts = credit_parts_with_cost(purchase.supplier_id)
    if not parts:
        return _ZERO
    left = min(left, supplier_credit_with_cost(purchase.supplier_id))
    if left <= 0:
        return _ZERO
    # rows already on the purchase count toward the cap too (receive calls this with none)
    room = MAX_PAYMENTS - PurchasePayment.objects.filter(purchase_id=purchase.pk).count()
    placed = _ZERO
    for part in parts[: max(room, 0)]:
        if left <= 0:
            break
        take = min(part.free, left)
        row = insert_payment(
            purchase,
            who=who,
            entry_key=uuid4(),
            paid_on=part.paid_on,
            method=part.method,
            amount=take,
            reference=part.reference,
            supplier_payment=SupplierPayment(pk=part.payment_id),
        )
        if row is None:
            raise RuntimeError("credit allocation key conflict")
        left -= take
        placed += take
    return placed


# ---- void: the payments of a voided purchase -----------------------------------------------------


@dataclass(frozen=True)
class VoidedPayments:
    count: int
    paid: Decimal  # everything that was live on the purchase
    returned: Decimal  # allocations: back to their headers' credit
    credited: Decimal  # single payments: now "overpaid" credit headers (supplier only)


def void_purchase_payments(
    purchase: Purchase, *, who: Actor, now: datetime, reason: str
) -> VoidedPayments:
    """Void every live payment of a purchase that is being voided. The money stays: an
    allocation's amount is credit again on its header; a single payment becomes an `overpaid`
    header (same date, type, reference) when the purchase has a supplier. Without a supplier the
    plan-018 behaviour stays (the payments are only voided)."""
    rows = list(
        PurchasePayment.objects.select_for_update(of=("self",))
        .filter(purchase_id=purchase.pk, voided_at__isnull=True)
        .order_by("id")
    )
    returned = credited = _ZERO
    for row in rows:
        _void_row(row, who=who, now=now, reason=reason)
        if row.supplier_payment_id is not None:
            returned += row.amount
        elif purchase.supplier_id is not None:
            _credit_header(purchase, row, row.amount, who=who)
            credited += row.amount
    paid = sum((r.amount for r in rows), _ZERO)
    return VoidedPayments(len(rows), paid, returned, credited)


# ---- an overpaid purchase: trim, then convert ----------------------------------------------------


@dataclass(frozen=True)
class Released:
    trimmed: Decimal  # taken back from supplier-payment allocations
    converted: Decimal  # cut from single payments into credit headers

    @property
    def total(self) -> Decimal:
        return self.trimmed + self.converted


def release_excess(purchase: Purchase, *, who: Actor) -> Released:
    """Turn what was paid above the payable of a purchase WITH a supplier into supplier credit:
    1. trim supplier-payment allocations, newest first (void + a smaller one in its place);
    2. then take the newest single payments: void, re-insert what still fits (> 0), and write the
       cut part as an `overpaid` header.
    Same transaction as the change that lowered the payable; the caller holds the Purchase row
    lock and has stored the new lines / bill total. Re-inserts count toward MAX_PAYMENTS: at the
    cap ValidationFailed (key `__all__`) is raised before anything is written. A purchase with no
    supplier keeps showing Overpaid (nothing happens). Idempotent."""
    none = Released(_ZERO, _ZERO)
    if purchase.supplier_id is None or purchase.voided_at is not None:
        return none
    payable, paid = money_state(purchase.pk)
    excess = rules.overpaid(payable, paid)
    if excess <= 0:
        return none
    live = list(
        PurchasePayment.objects.select_for_update(of=("self",))
        .filter(purchase_id=purchase.pk, voided_at__isnull=True)
        .order_by("-id")
    )
    ordered = [r for r in live if r.supplier_payment_id is not None] + [
        r for r in live if r.supplier_payment_id is None
    ]
    cuts: list[tuple[PurchasePayment, Decimal]] = []
    left = excess
    for row in ordered:
        if left <= 0:
            break
        cut = min(left, row.amount)
        cuts.append((row, cut))
        left -= cut
    refills = sum(1 for row, cut in cuts if row.amount > cut)
    if PurchasePayment.objects.filter(purchase_id=purchase.pk).count() + refills > MAX_PAYMENTS:
        raise ValidationFailed(errors={"__all__": [TOO_MANY_PAYMENTS]})
    now = timezone.now()
    trimmed = converted = _ZERO
    for row, cut in cuts:
        keep = row.amount - cut
        if row.supplier_payment_id is not None:
            _void_row(row, who=who, now=now, reason=_LOWERED)
            trimmed += cut
        else:
            _void_row(row, who=who, now=now, reason=_LOWERED)
            _credit_header(purchase, row, cut, who=who)
            converted += cut
        if keep > 0:
            insert_payment(
                purchase,
                who=who,
                entry_key=uuid4(),
                paid_on=row.paid_on,
                method=row.method,
                amount=keep,
                reference=row.reference,
                supplier_payment=(
                    None
                    if row.supplier_payment_id is None
                    else SupplierPayment(pk=row.supplier_payment_id)
                ),
            )
    return Released(trimmed, converted)
