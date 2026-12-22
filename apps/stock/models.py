"""Stock data and DB constraints only. Rules live in services/ (writes), selectors/ (reads) and
rules.py (pure). The invariant triggers are in migration 0002_db_guards."""

from django.conf import settings
from django.db import models
from django.db.models import F, Func, Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

MAX_QTY = 99_999
MAX_UNIT_COST = 100_000  # exclusive: numeric(10, 2) rates stay below 100,000.00
MAX_CREDIT = 10**8  # exclusive


def _user_fk() -> models.ForeignKey:
    """Author columns: PROTECT, null = SYSTEM."""
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )


class Supplier(models.Model):
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    vat_no = models.CharField(max_length=20, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    active = models.BooleanField(default=True)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)  # the stale-form stamp

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(name__regex=r"\S"), name="stk_supplier_name_filled"),
            models.UniqueConstraint(Lower("name"), name="stk_supplier_name_ci"),
        ]

    def __str__(self) -> str:
        return self.name


class PayState(models.TextChoices):
    """What a purchase owes its supplier (plan-018). Written by the services under the Purchase
    row lock and frozen when the purchase is voided. "Overpaid" is not stored: it is worked out
    from the amounts, for viewers who may see them (D3)."""

    UNTRACKED = "untracked", _("Not tracked")  # made before plan-018, no payment recorded yet
    UNPAID = "unpaid", _("Not paid")
    PARTIAL = "partial", _("Part paid")
    PAID = "paid", _("Paid")


DUE_STATES = (PayState.UNPAID, PayState.PARTIAL)


class SupplierPayMethod(models.TextChoices):
    CASH = "cash", _("Cash")
    BANK_TRANSFER = "bank_transfer", _("Bank transfer")
    CARD = "card", _("Card")
    CHEQUE = "cheque", _("Cheque")
    OTHER = "other", _("Other")


class Purchase(models.Model):
    # "ACQ-2026-000045": one global sequence, never reset; the year (Rome, at creation) is display
    # only. The sequence and its function come from migration 0006, which also numbered the
    # purchases made before it in id order; a trigger keeps the number fixed.
    number = models.CharField(
        max_length=20,
        unique=True,
        db_default=Func(function="stock_purchase_next_number", output_field=models.CharField()),
    )
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.PROTECT, related_name="purchases"
    )
    date = models.DateField()
    invoice_ref = models.CharField(max_length=60, blank=True)
    note = models.CharField(max_length=500, blank=True)
    # Copied from ShopSettings at entry (Q23); never converted and never edited.
    rates_include_vat = models.BooleanField()
    entry_key = models.UUIDField(unique=True)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = _user_fk()
    void_reason = models.CharField(max_length=300, blank=True)
    # plan-019: a confirmed purchase is never edited again (only the owner may still void it).
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = _user_fk()
    # What the supplier is paid, when it differs from the lines (IVA on rates typed without it,
    # shipping, a discount). Null = the live lines total. Required when the rates exclude IVA.
    bill_total = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    pay_state = models.CharField(max_length=10, choices=PayState.choices, default=PayState.UNPAID)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [
            models.Index(F("date").desc(), F("id").desc(), name="stk_purchase_date"),
            models.Index(F("created_by").asc(), F("created_at").desc(), name="stk_purchase_author"),
            models.Index(F("supplier").asc(), F("date").desc(), name="stk_purchase_supplier"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True, voided_by__isnull=True)
                | Q(voided_at__isnull=False, voided_by__isnull=False),
                name="stk_purchase_void_pair",
            ),
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True) | Q(void_reason__regex=r"\S"),
                name="stk_purchase_void_reason",
            ),
            models.CheckConstraint(
                condition=Q(confirmed_at__isnull=True, confirmed_by__isnull=True)
                | Q(confirmed_at__isnull=False, confirmed_by__isnull=False),
                name="stk_purchase_confirm_pair",
            ),
            models.CheckConstraint(
                condition=Q(bill_total__isnull=True)
                | Q(bill_total__gte=0, bill_total__lt=MAX_CREDIT),
                name="stk_purchase_bill_range",
            ),
            models.CheckConstraint(
                condition=Q(pay_state__in=PayState.values), name="stk_purchase_pay_state"
            ),
        ]

    def __str__(self) -> str:
        return f"Purchase {self.number}"


class PurchaseLine(models.Model):
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name="lines")
    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="purchase_lines"
    )
    position = models.PositiveSmallIntegerField(default=0)
    qty = models.PositiveIntegerField()
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2)
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["purchase_id", "position", "id"]
        indexes = [models.Index(fields=["variant"], name="stk_pline_variant")]
        constraints = [
            models.CheckConstraint(
                condition=Q(qty__gte=1, qty__lte=MAX_QTY), name="stk_pline_qty_range"
            ),
            models.CheckConstraint(
                condition=Q(unit_cost__gte=0, unit_cost__lt=MAX_UNIT_COST),
                name="stk_pline_cost_range",
            ),
            models.UniqueConstraint(
                fields=["purchase", "variant"],
                condition=Q(voided_at__isnull=True),
                name="stk_pline_one_variant",
            ),
        ]

    def __str__(self) -> str:
        return f"Line #{self.pk}: {self.qty} x variant {self.variant_id}"


class SupplierPayOrigin(models.TextChoices):
    PAYMENT = "payment", _("Payment")  # money paid on purpose (Pay supplier)
    OVERPAID = "overpaid", _("Overpaid")  # cut off a purchase payment: credit only, no allocations


class SupplierPayment(models.Model):
    """One payment to a supplier that may cover several purchases (plan-020). Its parts on
    purchases are PurchasePayment rows ("allocations", `supplier_payment` set). The part of
    `amount` that no live allocation holds is the supplier's credit: derived, never stored.
    Append-only like PurchasePayment (a trigger lets only the void columns change, once); the
    migration also adds the deferred sum checks. Reports never sum `amount` over allocations."""

    supplier = models.ForeignKey(
        Supplier, on_delete=models.PROTECT, related_name="supplier_payments"
    )
    paid_on = models.DateField()
    method = models.CharField(max_length=16, choices=SupplierPayMethod.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reference = models.CharField(max_length=80, blank=True)
    origin = models.CharField(
        max_length=10, choices=SupplierPayOrigin.choices, default=SupplierPayOrigin.PAYMENT
    )
    # origin "overpaid": the purchase whose payment was cut (credit made by an edit or a void)
    source_purchase = models.ForeignKey(
        Purchase, null=True, blank=True, on_delete=models.PROTECT, related_name="credit_headers"
    )
    entry_key = models.UUIDField(unique=True)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = _user_fk()
    void_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-paid_on", "-id"]
        indexes = [models.Index(fields=["supplier", "paid_on"], name="stk_spay_supplier")]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0, amount__lt=MAX_CREDIT), name="stk_spay_amount_range"
            ),
            models.CheckConstraint(
                condition=Q(method__in=SupplierPayMethod.values), name="stk_spay_method"
            ),
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True, voided_by__isnull=True)
                | Q(voided_at__isnull=False, voided_by__isnull=False),
                name="stk_spay_void_pair",
            ),
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True) | Q(void_reason__regex=r"\S"),
                name="stk_spay_void_reason",
            ),
            models.CheckConstraint(
                condition=Q(origin="payment", source_purchase__isnull=True)
                | Q(origin="overpaid", source_purchase__isnull=False),
                name="stk_spay_origin",
            ),
        ]

    def __str__(self) -> str:
        return f"Supplier payment #{self.pk} {self.amount}"


class PurchasePayment(models.Model):
    """One payment to the supplier of a purchase (plan-018). Append-only: a mistake is voided
    (a trigger lets only the void columns change, once) and never edited or deleted."""

    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name="payments")
    paid_on = models.DateField()
    method = models.CharField(max_length=16, choices=SupplierPayMethod.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reference = models.CharField(max_length=80, blank=True)  # bank or card reference
    # plan-020: set when this row is the part of a supplier payment that sits on the purchase
    supplier_payment = models.ForeignKey(
        SupplierPayment,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    entry_key = models.UUIDField(unique=True)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = _user_fk()
    void_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["paid_on", "id"]
        indexes = [
            models.Index(fields=["purchase", "paid_on", "id"], name="stk_ppay_purchase"),
            models.Index(
                "purchase",
                condition=Q(supplier_payment__isnull=True, voided_at__isnull=True),
                name="stk_ppay_single_live",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0, amount__lt=MAX_CREDIT), name="stk_ppay_amount_range"
            ),
            models.CheckConstraint(
                condition=Q(method__in=SupplierPayMethod.values), name="stk_ppay_method"
            ),
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True, voided_by__isnull=True)
                | Q(voided_at__isnull=False, voided_by__isnull=False),
                name="stk_ppay_void_pair",
            ),
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True) | Q(void_reason__regex=r"\S"),
                name="stk_ppay_void_reason",
            ),
        ]

    def __str__(self) -> str:
        return f"Payment #{self.pk} {self.amount}"


class LotSource(models.TextChoices):
    PURCHASE = "purchase"
    ADJUSTMENT = "adjustment"


class StockLot(models.Model):
    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="stock_lots"
    )
    purchase_line = models.OneToOneField(
        PurchaseLine, null=True, blank=True, on_delete=models.PROTECT, related_name="lot"
    )
    source = models.CharField(max_length=12, choices=LotSource.choices)
    received_on = models.DateField()  # FIFO age: the purchase date
    qty_in = models.PositiveIntegerField()
    qty_left = models.IntegerField()
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2)
    cost_includes_vat = models.BooleanField()
    voided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["received_on", "id"]
        indexes = [
            models.Index(
                "variant",
                "received_on",
                "id",
                condition=Q(qty_left__gt=0),
                name="stk_lot_fifo",
            ),
            models.Index(
                F("variant").asc(),
                F("source").asc(),
                F("received_on").desc(),
                F("id").desc(),
                name="stk_lot_hist",
            ),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(qty_in__gt=0), name="stk_lot_qty_in_pos"),
            models.CheckConstraint(
                condition=Q(qty_left__gte=0, qty_left__lte=F("qty_in")), name="stk_lot_qty_left"
            ),
            models.CheckConstraint(
                condition=Q(unit_cost__gte=0, unit_cost__lt=MAX_UNIT_COST),
                name="stk_lot_cost_range",
            ),
            models.CheckConstraint(
                condition=Q(source="purchase", purchase_line__isnull=False)
                | (~Q(source="purchase") & Q(purchase_line__isnull=True)),
                name="stk_lot_source_line",
            ),
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True) | Q(qty_left=0), name="stk_lot_void_empty"
            ),
        ]

    def __str__(self) -> str:
        return f"Lot #{self.pk}: {self.qty_left}/{self.qty_in} of variant {self.variant_id}"


class VariantStock(models.Model):
    """The one lock row per variant. Counters change only through the stock services."""

    variant = models.OneToOneField(
        "catalogue.Variant", primary_key=True, on_delete=models.CASCADE, related_name="stock"
    )
    on_hand = models.IntegerField(default=0)
    reserved = models.IntegerField(default=0)  # stays 0 until plan-005
    damaged = models.IntegerField(default=0)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(on_hand__gte=0), name="stk_vs_on_hand_nonneg"),
            models.CheckConstraint(condition=Q(reserved__gte=0), name="stk_vs_reserved_nonneg"),
            models.CheckConstraint(condition=Q(damaged__gte=0), name="stk_vs_damaged_nonneg"),
            models.CheckConstraint(
                condition=Q(reserved__lte=F("on_hand")), name="stk_vs_reserved_le_on_hand"
            ),
        ]

    def __str__(self) -> str:
        return f"Stock of variant {self.variant_id}"


class DamagedSource(models.TextChoices):
    STOCK = "stock"
    RETURN = "return"


class DamagedLot(models.Model):
    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="damaged_lots"
    )
    lot = models.ForeignKey(StockLot, on_delete=models.PROTECT, related_name="damaged_lots")
    source = models.CharField(max_length=8, choices=DamagedSource.choices)
    qty_in = models.PositiveIntegerField()
    qty_left = models.IntegerField()
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2)  # copied from the lot
    cost_includes_vat = models.BooleanField()  # copied from the lot
    note = models.CharField(max_length=300, blank=True)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index("variant", condition=Q(qty_left__gt=0), name="stk_dlot_open"),
            models.Index(F("created_at").desc(), name="stk_dlot_created"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(qty_in__gt=0), name="stk_dlot_qty_in_pos"),
            models.CheckConstraint(
                condition=Q(qty_left__gte=0, qty_left__lte=F("qty_in")), name="stk_dlot_qty_left"
            ),
            models.CheckConstraint(
                condition=Q(unit_cost__gte=0, unit_cost__lt=MAX_UNIT_COST),
                name="stk_dlot_cost_range",
            ),
        ]

    def __str__(self) -> str:
        return f"Damaged lot #{self.pk}: {self.qty_left}/{self.qty_in}"


class SupplierCredit(models.Model):
    """A note of what a supplier owes back. Not a ledger entry (D0006)."""

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="credits")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    note = models.CharField(max_length=300, blank=True)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gte=0, amount__lt=MAX_CREDIT), name="stk_credit_amount_range"
            )
        ]

    def __str__(self) -> str:
        return f"Credit #{self.pk} {self.amount}"


class MovementKind(models.TextChoices):
    PURCHASE_IN = "purchase_in"
    PURCHASE_FIX = "purchase_fix"
    ADJUST_IN = "adjust_in"
    ADJUST_OUT = "adjust_out"
    DAMAGED_IN = "damaged_in"
    WRITE_OFF = "write_off"
    REPAIR_IN = "repair_in"
    SUPPLIER_RETURN = "supplier_return"
    SALE_OUT = "sale_out"


def _shape(kind: str, condition: Q) -> Q:
    return Q(kind=kind) & condition


_LOT = Q(lot__isnull=False)
_LINE = Q(purchase_line__isnull=False)
_DLOT = Q(damaged_lot__isnull=False)
_OLINE = Q(order_line__isnull=False)


class StockMovement(models.Model):
    """Append-only (DB trigger). Two signed deltas, so both buckets reconcile per variant."""

    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="stock_movements"
    )
    kind = models.CharField(max_length=16, choices=MovementKind.choices)
    on_hand_delta = models.IntegerField()
    damaged_delta = models.IntegerField()
    lot = models.ForeignKey(
        StockLot, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    damaged_lot = models.ForeignKey(
        DamagedLot, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    purchase_line = models.ForeignKey(
        PurchaseLine, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    supplier_credit = models.ForeignKey(
        SupplierCredit, null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    # plan-005: a string FK, so stock never imports orders (its migration depends on orders.0001)
    order_line = models.ForeignKey(
        "orders.OrderLine", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    batch = models.UUIDField()
    reason = models.CharField(max_length=20, blank=True)
    note = models.CharField(max_length=300, blank=True)
    user = _user_fk()  # null = SYSTEM
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-at", "-id"]
        indexes = [
            models.Index(F("variant").asc(), F("at").desc(), name="stk_move_variant_at"),
            models.Index(F("kind").asc(), F("at").desc(), name="stk_move_kind_at"),
            models.Index("batch", name="stk_move_batch"),
        ]
        constraints = [
            models.CheckConstraint(
                name="stk_move_shape",
                condition=(
                    _shape(
                        "purchase_in",
                        Q(on_hand_delta__gt=0, damaged_delta=0) & _LOT & _LINE,
                    )
                    | _shape(
                        "purchase_fix",
                        ~Q(on_hand_delta=0) & Q(damaged_delta=0) & _LOT & _LINE,
                    )
                    | _shape("adjust_in", Q(on_hand_delta__gt=0, damaged_delta=0) & _LOT)
                    | _shape("adjust_out", Q(on_hand_delta__lt=0, damaged_delta=0) & _LOT)
                    | _shape(
                        "damaged_in",
                        Q(on_hand_delta__lt=0, damaged_delta=-F("on_hand_delta")) & _LOT & _DLOT,
                    )
                    | _shape("write_off", Q(on_hand_delta=0, damaged_delta__lt=0) & _DLOT)
                    | _shape(
                        "repair_in",
                        Q(damaged_delta__lt=0, on_hand_delta=-F("damaged_delta")) & _LOT & _DLOT,
                    )
                    | _shape(
                        "sale_out",
                        Q(on_hand_delta__lt=0, damaged_delta=0) & _LOT & _OLINE,
                    )
                    | _shape(
                        "supplier_return",
                        Q(supplier_credit__isnull=False)
                        & (
                            Q(on_hand_delta__lt=0, damaged_delta=0) & _LOT
                            | Q(on_hand_delta=0, damaged_delta__lt=0) & _DLOT
                        ),
                    )
                ),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.on_hand_delta:+d} variant {self.variant_id}"


class ReservationStatus(models.TextChoices):
    ACTIVE = "active"
    RELEASED = "released"
    CONSUMED = "consumed"


class StockReservation(models.Model):
    """Units held for one order line (one row per line). The status moves once: active ->
    released | consumed (DB trigger). `VariantStock.reserved` = Σ qty of the active rows, which
    the deferred constraint trigger checks at COMMIT."""

    order_line = models.OneToOneField(
        "orders.OrderLine", on_delete=models.PROTECT, related_name="stock_reservation"
    )
    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="stock_reservations"
    )
    qty = models.PositiveIntegerField()
    status = models.CharField(
        max_length=8, choices=ReservationStatus.choices, default=ReservationStatus.ACTIVE
    )
    created_at = models.DateTimeField(default=timezone.now)
    changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [
            models.Index("variant", condition=Q(status="active"), name="stk_resv_active"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(qty__gte=1, qty__lte=MAX_QTY), name="stk_resv_qty_range"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["active", "released", "consumed"]),
                name="stk_resv_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"Reservation line {self.order_line_id}: {self.qty} ({self.status})"


class OrderLineLot(models.Model):
    """The FIFO parts of a delivered line (D0003). Owner-only (cost). Returns put units back
    into these lots; `returned_qty` stops a double restock."""

    order_line = models.ForeignKey(
        "orders.OrderLine", on_delete=models.PROTECT, related_name="stock_lots"
    )
    lot = models.ForeignKey(StockLot, on_delete=models.PROTECT, related_name="order_line_lots")
    qty = models.PositiveIntegerField()
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2)  # copied at consumption
    returned_qty = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["order_line", "lot"], name="stk_oll_one_per_lot"),
            models.CheckConstraint(condition=Q(qty__gte=1, qty__lte=MAX_QTY), name="stk_oll_qty"),
            models.CheckConstraint(
                condition=Q(returned_qty__gte=0, returned_qty__lte=F("qty")),
                name="stk_oll_returned_range",
            ),
            models.CheckConstraint(
                condition=Q(unit_cost__gte=0, unit_cost__lt=MAX_UNIT_COST),
                name="stk_oll_cost_range",
            ),
        ]

    def __str__(self) -> str:
        return f"Line {self.order_line_id} took {self.qty} from lot {self.lot_id}"
