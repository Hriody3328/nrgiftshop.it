"""Orders, lines, the payment ledger and credits (plan-005). Data and DB constraints only: rules
live in services/ (writes) and selectors (reads). The trigger guards are in `0002_db_guards`.

No cost columns live here: cost and profit are in the owner-only `OrderLineCost` and
`OrderCost`, so staff screens, exports and emails cannot leak them by accident.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Func, Q
from django.db.models.functions import Coalesce, Lower, Upper
from django.utils import timezone

MAX_MONEY = 10**8  # exclusive: numeric(10, 2)
MAX_LINE_UNITS = 999
SEQUENCE = "orders_order_number_seq"


def _money() -> models.DecimalField:
    return models.DecimalField(max_digits=10, decimal_places=2)


def _user_fk(related_name: str = "+") -> models.ForeignKey:
    """Author columns: PROTECT, null = system."""
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name=related_name,
    )


class Channel(models.TextChoices):
    ONLINE = "online"
    STORE = "store"


class OrderStatus(models.TextChoices):
    NEW = "new"
    CONFIRMED = "confirmed"
    SHIPPED = "shipped"
    READY_FOR_PICKUP = "ready_for_pickup"
    DELIVERED = "delivered"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    DELIVERY_REFUSED = "delivery_refused"
    PARTIALLY_RETURNED = "partially_returned"
    RETURNED = "returned"


class DeliveryMethod(models.TextChoices):
    STANDARD = "standard"
    EXPRESS = "express"
    PICKUP = "pickup"


class CancelRequestOutcome(models.TextChoices):
    """How a customer's cancel request ended; "" while it is open (or was never made)."""

    NONE = "", "Open or none"
    APPROVED = "approved"
    DECLINED = "declined"


class PaymentOption(models.TextChoices):
    A = "A"  # pay in full with PayPal
    B = "B"  # deposit with PayPal, the rest on delivery
    C = "C"  # pay later (Verified customers)


class Order(models.Model):
    # Postgres sequence -> "NR-2026-000123". One global sequence, never reset; the year is only
    # display (created by migration 0001 together with the function below).
    number = models.CharField(
        max_length=20,
        unique=True,
        db_default=Func(function="orders_next_number", output_field=models.CharField()),
    )
    channel = models.CharField(max_length=6, choices=Channel.choices, default=Channel.ONLINE)
    status = models.CharField(max_length=20, choices=OrderStatus.choices, default=OrderStatus.NEW)
    previous_status = models.CharField(max_length=20, choices=OrderStatus.choices, blank=True)
    needs_review = models.BooleanField(default=False)
    review_reason = models.CharField(max_length=200, blank=True)

    # Who and where. Store orders have no email, delivery method or payment option.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="orders",
    )
    email = models.EmailField(null=True, blank=True)  # noqa: DJ001
    name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    language = models.CharField(max_length=2, default="it")
    # Address snapshot (plan-007 owns saved addresses; there is no Address FK here).
    addr_recipient = models.CharField(max_length=150, blank=True)
    addr_street = models.CharField(max_length=150, blank=True)
    addr_cap = models.CharField(max_length=5, blank=True)
    addr_city = models.CharField(max_length=80, blank=True)
    addr_province = models.CharField(max_length=2, blank=True)
    addr_phone = models.CharField(max_length=30, blank=True)
    addr_notes = models.CharField(max_length=300, blank=True)
    delivery_method = models.CharField(  # noqa: DJ001
        max_length=10, choices=DeliveryMethod.choices, null=True, blank=True
    )
    payment_option = models.CharField(  # noqa: DJ001
        max_length=1, choices=PaymentOption.choices, null=True, blank=True
    )

    # Money, frozen at placement (DB trigger). A correction is an owner credit.
    subtotal = _money()
    savings = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    coupon_code = models.CharField(max_length=40, blank=True)  # snapshot; no coupon FK
    coupon_discount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    shipping_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total = _money()
    deposit_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    # Guest access, PayPal return link, pickup PIN (derived from pin_version, never stored).
    access_token_hash = models.CharField(max_length=64, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    pay_token_hash = models.CharField(max_length=64, blank=True)
    pay_token_expires_at = models.DateTimeField(null=True, blank=True)
    pay_token_used_at = models.DateTimeField(null=True, blank=True)
    pin_version = models.PositiveSmallIntegerField(default=0)
    pin_failures = models.PositiveSmallIntegerField(default=0)

    checkout_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    cancel_requested_at = models.DateTimeField(null=True, blank=True)
    cancel_request_reason = models.CharField(max_length=300, blank=True)
    # plan-008: how the request ended. "Open" is defined once, in `selectors.open_cancel_request_q`.
    cancel_request_closed_at = models.DateTimeField(null=True, blank=True)
    cancel_request_outcome = models.CharField(
        max_length=10, blank=True, choices=CancelRequestOutcome.choices
    )
    terms_version = models.CharField(max_length=20, blank=True)
    privacy_version = models.CharField(max_length=20, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)  # New orders only

    # Hoarding limits (V18, V20): hashes, blanked 90 days after a final status.
    placed_ip_key = models.CharField(max_length=64, blank=True)
    placed_session_hash = models.CharField(max_length=64, blank=True)
    # True only when the customer was logged in at placement (V20): a guest order linked to an
    # account later must not count against that account's open-order limit.
    placed_while_logged_in = models.BooleanField(default=False)
    created_by = _user_fk()  # staff author of a store order

    created_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    expired_at = models.DateTimeField(null=True, blank=True)
    cancelling_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    refused_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index("placed_ip_key", condition=Q(status="new"), name="ord_new_ip_key"),
            models.Index("placed_session_hash", condition=Q(status="new"), name="ord_new_session"),
            models.Index("user", condition=Q(status="new"), name="ord_new_user"),
            models.Index("expires_at", condition=Q(status="new"), name="ord_new_expires"),
            models.Index(F("status").asc(), F("created_at").desc(), name="ord_status_created"),
            models.Index("email", name="ord_email"),
            # plan-008 portal lists
            models.Index(F("id").desc(), condition=Q(needs_review=True), name="ord_review"),
            models.Index(
                "cancel_requested_at",
                condition=Q(cancel_requested_at__isnull=False)
                & Q(cancel_request_closed_at__isnull=True)
                & Q(status__in=["new", "confirmed"]),
                name="ord_cancel_open",
            ),
            models.Index(
                "delivery_method",
                "status",
                condition=Q(status__in=["confirmed", "shipped", "ready_for_pickup"]),
                name="ord_open_delivery",
            ),
            models.Index(
                F("delivered_at").desc(),
                condition=Q(delivered_at__isnull=False),
                name="ord_delivered_at",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=OrderStatus.values), name="ord_status_valid"
            ),
            models.CheckConstraint(
                condition=Q(previous_status="") | Q(previous_status__in=OrderStatus.values),
                name="ord_previous_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(channel__in=Channel.values), name="ord_channel_valid"
            ),
            models.CheckConstraint(
                condition=Q(delivery_method__isnull=True)
                | Q(delivery_method__in=DeliveryMethod.values),
                name="ord_delivery_method_valid",
            ),
            models.CheckConstraint(
                condition=Q(payment_option__isnull=True) | Q(payment_option__in=["A", "B", "C"]),
                name="ord_payment_option_valid",
            ),
            models.CheckConstraint(
                condition=Q(channel="store")
                | (
                    Q(email__isnull=False, delivery_method__isnull=False)
                    & Q(payment_option__isnull=False)
                    & Q(email__regex=r"\S")
                ),
                name="ord_online_needs_contact",
            ),
            models.CheckConstraint(
                condition=Q(
                    subtotal__gte=0,
                    savings__gte=0,
                    coupon_discount__gte=0,
                    shipping_fee__gte=0,
                    total__lt=MAX_MONEY,
                ),
                name="ord_money_ranges",
            ),
            models.CheckConstraint(
                condition=Q(total=F("subtotal") - F("coupon_discount") + F("shipping_fee")),
                name="ord_total_formula",
            ),
            models.CheckConstraint(condition=Q(total__gt=0), name="ord_total_positive"),
            models.CheckConstraint(
                condition=Q(coupon_discount=0) | ~Q(coupon_code=""),
                name="ord_coupon_needs_code",
            ),
            models.CheckConstraint(
                condition=Q(deposit_amount__gte=0, deposit_amount__lte=F("total")),
                name="ord_deposit_range",
            ),
            models.CheckConstraint(
                condition=~Q(payment_option="B") | Q(deposit_amount__gt=0),
                name="ord_b_needs_deposit",
            ),
            models.CheckConstraint(
                condition=Q(cancel_request_outcome__in=CancelRequestOutcome.values)
                & (
                    Q(cancel_request_closed_at__isnull=True, cancel_request_outcome="")
                    | Q(cancel_request_closed_at__isnull=False, cancel_requested_at__isnull=False)
                    & ~Q(cancel_request_outcome="")
                ),
                name="ord_cancel_req_outcome",
            ),
        ]

    def __str__(self) -> str:
        return self.number


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="lines")
    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="order_lines"
    )
    position = models.PositiveSmallIntegerField(default=0)
    # Snapshots: what the customer saw, kept even when the catalogue changes.
    product_name_it = models.CharField(max_length=200)
    product_name_en = models.CharField(max_length=200, blank=True)
    variant_label_it = models.CharField(max_length=200, blank=True)
    variant_label_en = models.CharField(max_length=200, blank=True)
    sku = models.CharField(max_length=32)
    qty = models.PositiveIntegerField()
    list_price = _money()
    unit_price = _money()
    coupon_share = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    gift_note = models.CharField(max_length=200, blank=True)
    gift_wrap = models.BooleanField(default=False)

    class Meta:
        ordering = ["order_id", "position", "id"]
        indexes = [models.Index("variant", name="ord_line_variant")]
        constraints = [
            models.CheckConstraint(
                condition=Q(qty__gte=1, qty__lte=MAX_LINE_UNITS), name="ord_line_qty_range"
            ),
            models.CheckConstraint(
                condition=Q(
                    list_price__gte=0,
                    unit_price__gte=0,
                    coupon_share__gte=0,
                    list_price__lt=MAX_MONEY,
                    unit_price__lt=MAX_MONEY,
                ),
                name="ord_line_money_ranges",
            ),
            models.CheckConstraint(
                condition=Q(unit_price__lte=F("list_price")), name="ord_line_unit_le_list"
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gte=0) & Q(coupon_share__lte=F("unit_price") * F("qty")),
                name="ord_line_share_le_line",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.qty} x {self.sku} ({self.order_id})"


class OrderLineCost(models.Model):
    """Owner-only. Filled at delivery from the FIFO lots. Staff code paths never import it."""

    order_line = models.OneToOneField(OrderLine, on_delete=models.PROTECT, related_name="cost_row")
    cost_total = models.DecimalField(max_digits=12, decimal_places=2)
    profit = models.DecimalField(max_digits=12, decimal_places=2)
    computed_at = models.DateTimeField(default=timezone.now)
    cost_mixed_vat = models.BooleanField(default=False)  # lots with and without IVA were mixed

    def __str__(self) -> str:
        return f"cost of line {self.order_line_id}"


class OrderCost(models.Model):
    """Owner-only per-order cost (what the carrier charged the shop)."""

    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="cost_row")
    shipping_cost_to_shop = models.DecimalField(max_digits=10, decimal_places=2)
    computed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(shipping_cost_to_shop__gte=0, shipping_cost_to_shop__lt=MAX_MONEY),
                name="ord_cost_range",
            )
        ]

    def __str__(self) -> str:
        return f"cost of order {self.order_id}"


class OrderEvent(models.Model):
    """The append-only timeline (DB trigger). `data` never holds cost, PII or secrets."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="events")
    type = models.CharField(max_length=40)
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, blank=True)
    user = _user_fk()
    reason = models.CharField(max_length=300, blank=True)
    data = models.JSONField(default=dict, blank=True)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["at", "id"]
        indexes = [models.Index("order", "at", name="ord_event_order_at")]

    def __str__(self) -> str:
        return f"{self.type} on order {self.order_id}"


DETAIL_FIELDS = (
    "name",
    "phone",
    "addr_recipient",
    "addr_street",
    "addr_cap",
    "addr_city",
    "addr_province",
    "addr_phone",
    "addr_notes",
)


class OrderDetailChange(models.Model):
    """One edited contact / address field of an online order (plan-022 AC7): who, when, old and
    new value. Append-only by DB trigger; the only UPDATE allowed is the privacy erase, which
    blanks `old` and `new`. The values are PII, so they live here and never in `OrderEvent`."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="detail_changes")
    field = models.CharField(max_length=30)
    old = models.CharField(max_length=300, blank=True)
    new = models.CharField(max_length=300, blank=True)
    user = _user_fk()
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["at", "id"]
        indexes = [models.Index("order", "at", name="ord_detail_order_at")]
        constraints = [
            models.CheckConstraint(
                condition=Q(field__in=DETAIL_FIELDS), name="ord_detail_field_valid"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.field} on order {self.order_id}"


class PaymentKind(models.TextChoices):
    PAYMENT = "payment"
    REFUND = "refund"
    REVERSAL = "reversal"
    REINSTATEMENT = "reinstatement"


class PaymentMethod(models.TextChoices):
    PAYPAL = "paypal"
    CASH = "cash"
    CARD_TERMINAL = "card_terminal"
    BANK_TRANSFER = "bank_transfer"


_PAYPAL = Q(method="paypal")
_IDS_NULL = Q(
    paypal_capture_id__isnull=True,
    paypal_refund_id__isnull=True,
    paypal_event_key__isnull=True,
    paypal_fee__isnull=True,
    paypal_net__isnull=True,
    verified_at__isnull=True,
)


class Payment(models.Model):
    """The ledger (D0004). Append-only (DB trigger). plan-005 code writes only non-PayPal rows;
    PayPal rows come only through the plan-006 gate (D0006), which adds no column or CHECK."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    kind = models.CharField(max_length=13, choices=PaymentKind.choices)
    method = models.CharField(max_length=13, choices=PaymentMethod.choices)
    amount = _money()
    reference = models.CharField(max_length=100, blank=True)
    related_payment = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="related_rows"
    )
    paypal_capture_id = models.CharField(max_length=40, null=True, blank=True)  # noqa: DJ001
    paypal_refund_id = models.CharField(max_length=40, null=True, blank=True)  # noqa: DJ001
    paypal_event_key = models.CharField(max_length=80, null=True, blank=True)  # noqa: DJ001
    paypal_fee = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    paypal_net = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    recorded_by = _user_fk()  # staff; null for PayPal rows
    initiated_by = _user_fk()  # owner
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index("order", "id", name="ord_payment_order")]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0, amount__lt=MAX_MONEY), name="ord_pay_amount"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=PaymentKind.values), name="ord_pay_kind_valid"
            ),
            models.CheckConstraint(
                condition=Q(method__in=PaymentMethod.values), name="ord_pay_method_valid"
            ),
            # PayPal rows: no staff author and a PayPal id; other rows: no PayPal data at all.
            models.CheckConstraint(
                condition=~_PAYPAL
                | (
                    Q(recorded_by__isnull=True)
                    & (
                        Q(paypal_capture_id__isnull=False)
                        | Q(paypal_refund_id__isnull=False)
                        | Q(paypal_event_key__isnull=False)
                    )
                ),
                name="ord_pay_paypal_shape",
            ),
            models.CheckConstraint(condition=_PAYPAL | _IDS_NULL, name="ord_pay_other_no_paypal"),
            models.CheckConstraint(
                condition=~(_PAYPAL & Q(kind="payment")) | Q(paypal_capture_id__isnull=False),
                name="ord_pay_capture_id",
            ),
            models.CheckConstraint(
                condition=~(_PAYPAL & Q(kind="refund")) | Q(paypal_refund_id__isnull=False),
                name="ord_pay_refund_id",
            ),
            models.CheckConstraint(
                condition=~Q(kind__in=["reversal", "reinstatement"])
                | Q(related_payment__isnull=False),
                name="ord_pay_reversal_related",
            ),
            models.CheckConstraint(
                condition=Q(method__in=["paypal", "cash"]) | Q(reference__regex=r"\S"),
                name="ord_pay_reference",
            ),
            models.CheckConstraint(
                condition=~(_PAYPAL & Q(kind="payment")) | Q(verified_at__isnull=False),
                name="ord_pay_paypal_verified",
            ),
            models.UniqueConstraint(
                "paypal_capture_id",
                condition=Q(kind="payment", paypal_capture_id__isnull=False),
                name="ord_pay_capture_unique",
            ),
            models.UniqueConstraint(
                "paypal_refund_id",
                condition=Q(paypal_refund_id__isnull=False),
                name="ord_pay_refund_unique",
            ),
            models.UniqueConstraint(
                "paypal_event_key",
                condition=Q(paypal_event_key__isnull=False),
                name="ord_pay_event_unique",
            ),
            models.UniqueConstraint(
                "reference",
                condition=Q(kind="payment", method="bank_transfer"),
                name="ord_pay_bank_ref_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount} on order {self.order_id}"


class OrderCredit(models.Model):
    """Append-only (DB trigger). Σ credits ≤ total is a service rule; the links live on the
    rows that use a credit (`RefundAttempt.credit`, `ReturnRefund.credit`)."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="credits")
    amount = _money()
    reason = models.CharField(max_length=300)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index("order", name="ord_credit_order")]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0, amount__lt=MAX_MONEY), name="ord_credit_amount"
            ),
            models.CheckConstraint(condition=Q(reason__regex=r"\S"), name="ord_credit_reason"),
        ]

    def __str__(self) -> str:
        return f"credit {self.amount} on order {self.order_id}"


class MoneyFormKey(models.Model):
    """One-time key of a money-panel form (plan-008 R1). The caller supplies the `key` (a fresh
    uuid4 rendered on every GET); inserting it inside the order lock is what makes a second
    submit fail on the primary key. Append-only: a DB trigger (`orders_append_only`, like the
    ledger tables) refuses UPDATE and DELETE, so a used key can never be reused."""

    class Action(models.TextChoices):
        CREDIT = "credit"
        MANUAL_REFUND = "manual_refund"
        REVERSE = "reverse"
        PAYPAL_REFUND = "paypal_refund"
        RETURN_REFUND = "return_refund"  # plan-012

    key = models.UUIDField(primary_key=True, editable=False)  # no default: the caller sets it
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="money_form_keys")
    action = models.CharField(max_length=20, choices=Action.choices)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index("order", name="ord_formkey_order")]

    def __str__(self) -> str:
        return f"{self.action} key {self.key} on order {self.order_id}"


class TaxFreeState(models.TextChoices):
    ISSUED = "issued"
    VALIDATED = "validated"
    CANCELLED = "cancelled"


class TaxFreeReason(models.TextChoices):
    """The optional short choice that replaces a free-text note (no personal data)."""

    NONE = "", "None"
    REISSUED = "reissued", "Re-issued"
    CUSTOMS_REFUSED = "customs_refused", "Customs refused"
    OTHER = "other", "Other"


TAX_FREE_OTHER = "Other"  # the reserved operator name: the real name is in `operator_other`
TAX_FREE_NUMBER_REGEX = r"^[A-Z0-9][A-Z0-9-]{3,39}$"


class TaxFreeRecord(models.Model):
    """Information only (plan-023): a tax-free form was made for a counter sale. No money, VAT or
    stock column anywhere, and no passport or identity data. A DB trigger freezes the identity of
    the record (order, operator, number, author, time) and refuses DELETE; the state moves along
    the service's transitions. One non-cancelled record per order (partial UNIQUE)."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="tax_free_records")
    operator = models.CharField(max_length=40)
    operator_other = models.CharField(max_length=40, blank=True)
    form_number = models.CharField(max_length=40)  # trimmed and upper-cased by the service
    reason_choice = models.CharField(max_length=15, blank=True, choices=TaxFreeReason.choices)
    state = models.CharField(
        max_length=10, choices=TaxFreeState.choices, default=TaxFreeState.ISSUED
    )
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)
    validated_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index("order", "id", name="ord_taxfree_order")]
        constraints = [
            models.CheckConstraint(
                condition=Q(state__in=TaxFreeState.values), name="ord_taxfree_state_valid"
            ),
            models.CheckConstraint(
                condition=Q(reason_choice__in=TaxFreeReason.values),
                name="ord_taxfree_reason_valid",
            ),
            models.CheckConstraint(
                condition=Q(form_number__regex=TAX_FREE_NUMBER_REGEX),
                name="ord_taxfree_number_format",
            ),
            models.CheckConstraint(
                condition=Q(operator__regex=r"\S"), name="ord_taxfree_operator_set"
            ),
            models.CheckConstraint(
                condition=(Q(operator=TAX_FREE_OTHER) & Q(operator_other__regex=r"\S"))
                | (~Q(operator=TAX_FREE_OTHER) & Q(operator_other="")),
                name="ord_taxfree_other_shape",
            ),
            models.CheckConstraint(
                condition=Q(state="validated", validated_at__isnull=False)
                | (~Q(state="validated") & Q(validated_at__isnull=True)),
                name="ord_taxfree_validated_at",
            ),
            models.CheckConstraint(
                condition=Q(state="cancelled", cancelled_at__isnull=False)
                | (~Q(state="cancelled") & Q(cancelled_at__isnull=True)),
                name="ord_taxfree_cancelled_at",
            ),
            # One live record per sale; a voided form can be re-issued with a new record.
            models.UniqueConstraint(
                "order", condition=~Q(state="cancelled"), name="ord_taxfree_one_live"
            ),
            models.UniqueConstraint(
                Lower("operator"),
                Lower("operator_other"),
                Upper("form_number"),
                condition=~Q(state="cancelled"),  # a voided form's number can be used again
                name="ord_taxfree_number_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"tax free {self.pk} on order {self.order_id}"


# ---- returns (plan-012) --------------------------------------------------------------------------
class ReturnStatus(models.TextChoices):
    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    RECEIVED = "received"
    REFUNDING = "refunding"
    REFUNDED = "refunded"
    CLOSED = "closed"


class ReturnReason(models.TextChoices):
    CHANGED_MIND = "changed_mind"
    DAMAGED = "damaged"
    WRONG_ITEM = "wrong_item"
    OTHER = "other"


SHOP_FAULT = (ReturnReason.DAMAGED, ReturnReason.WRONG_ITEM)  # shipping may be refunded


class ReturnOrigin(models.TextChoices):
    CUSTOMER = "customer"
    PORTAL = "portal"


_RECEIVED_OR_LATER = ("received", "refunding", "refunded", "closed")


def _in_money_range(field: str) -> Q:
    return Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__gte": 0, f"{field}__lt": MAX_MONEY})


class CustomerReturn(models.Model):
    """A return of sold units (plan-012). Guarded by triggers (0012): no DELETE, a fixed status
    graph, money columns written once. `goods_value`, `shipping_refund`, `refund_total` and
    `adjust_reason` are owner-only money."""

    # "RES-2026-000001": its own sequence, never reset (migration 0012)
    number = models.CharField(
        max_length=20,
        unique=True,
        db_default=Func(function="orders_return_next_number", output_field=models.CharField()),
    )
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="returns")
    status = models.CharField(
        max_length=10, choices=ReturnStatus.choices, default=ReturnStatus.REQUESTED
    )
    origin = models.CharField(max_length=8, choices=ReturnOrigin.choices)
    reason = models.CharField(max_length=12, choices=ReturnReason.choices)
    # free text stays on the row; the privacy erase blanks the two notes
    customer_note = models.CharField(max_length=500, blank=True)
    staff_note = models.CharField(max_length=500, blank=True)
    outside_window = models.BooleanField(default=False)
    non_returnable = models.BooleanField(default=False)
    exception_reason = models.CharField(max_length=300, blank=True)
    decision_reason = models.CharField(max_length=300, blank=True)  # reject or close reason
    entry_key = models.UUIDField(unique=True)
    created_by = _user_fk()
    created_at = models.DateTimeField(default=timezone.now)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = _user_fk()
    received_at = models.DateTimeField(null=True, blank=True)
    received_by = _user_fk()
    finished_at = models.DateTimeField(null=True, blank=True)
    decided_by = _user_fk()
    goods_value = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    shipping_refund = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    refund_total = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    adjust_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index("order", "id", name="ord_return_order"),
            models.Index(F("status").asc(), F("created_at").desc(), name="ord_return_status"),
            models.Index(
                F("finished_at").desc(),
                condition=Q(finished_at__isnull=False),
                name="ord_return_finished",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=ReturnStatus.values), name="ord_return_status_valid"
            ),
            models.CheckConstraint(
                condition=Q(origin__in=ReturnOrigin.values), name="ord_return_origin_valid"
            ),
            models.CheckConstraint(
                condition=Q(reason__in=ReturnReason.values), name="ord_return_reason_valid"
            ),
            models.CheckConstraint(
                condition=_in_money_range("goods_value")
                & _in_money_range("shipping_refund")
                & _in_money_range("refund_total"),
                name="ord_return_money_ranges",
            ),
            models.CheckConstraint(
                condition=Q(outside_window=False, non_returnable=False)
                | Q(exception_reason__regex=r"\S"),
                name="ord_return_exception_reason",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["rejected", "closed"]) | Q(decision_reason__regex=r"\S"),
                name="ord_return_decision_reason",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=_RECEIVED_OR_LATER) | Q(goods_value__isnull=False),
                name="ord_return_goods_value",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["refunding", "refunded"]) | Q(refund_total__isnull=False),
                name="ord_return_refund_total",
            ),
            models.UniqueConstraint(
                "order",
                condition=Q(origin="customer", status__in=["requested", "approved"]),
                name="ord_return_one_open_request",
            ),
            models.UniqueConstraint(
                "order", condition=Q(status="refunding"), name="ord_return_one_refunding"
            ),
        ]

    def __str__(self) -> str:
        return self.number


class CustomerReturnLine(models.Model):
    """Units of one order line in a return. `qty` is what was asked; the four receive columns are
    written once (trigger)."""

    customer_return = models.ForeignKey(
        CustomerReturn, on_delete=models.PROTECT, related_name="lines"
    )
    order_line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="return_lines")
    variant = models.ForeignKey(
        "catalogue.Variant", on_delete=models.PROTECT, related_name="customer_return_lines"
    )
    position = models.PositiveSmallIntegerField(default=0)
    qty = models.PositiveIntegerField()
    qty_restock = models.PositiveIntegerField(null=True, blank=True)
    qty_damaged = models.PositiveIntegerField(null=True, blank=True)
    # the first unit (1-based) of the order line this return took: its coupon share is fixed
    first_unit = models.PositiveIntegerField(null=True, blank=True)
    value = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["customer_return_id", "position", "id"]
        constraints = [
            models.UniqueConstraint(
                "customer_return", "order_line", name="ord_returnline_one_per_line"
            ),
            models.CheckConstraint(
                condition=Q(qty__gte=1, qty__lte=MAX_LINE_UNITS), name="ord_returnline_qty"
            ),
            # the received counts and the value come together and never exceed what was asked
            models.CheckConstraint(
                condition=Q(qty_restock__isnull=True, qty_damaged__isnull=True, value__isnull=True)
                | Q(
                    qty_restock__isnull=False,
                    qty_damaged__isnull=False,
                    value__isnull=False,
                    qty_restock__lte=F("qty") - F("qty_damaged"),
                ),
                name="ord_returnline_received",
            ),
            models.CheckConstraint(
                condition=Q(first_unit__isnull=True) | Q(first_unit__gte=1),
                name="ord_returnline_first_unit",
            ),
            # NULL is allowed only when nothing of the line came back (or before the receive)
            models.CheckConstraint(
                condition=Q(first_unit__isnull=False)
                | Q(qty_restock__isnull=True)
                | Q(qty_restock=0, qty_damaged=0),
                name="ord_returnline_first_unit_set",
            ),
            models.CheckConstraint(
                condition=_in_money_range("value"), name="ord_returnline_value_range"
            ),
        ]

    def __str__(self) -> str:
        return f"Return line #{self.pk}: {self.qty} of order line {self.order_line_id}"


class ReturnPartKind(models.TextChoices):
    PAYPAL = "paypal"
    MANUAL = "manual"
    CREDIT = "credit"


class ReturnPartStatus(models.TextChoices):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    DROPPED = "dropped"


class ReturnRefund(models.Model):
    """A refund part of a return: one per payment row the money goes back to, plus at most the
    credit for what was never paid. Guarded by triggers (0012)."""

    customer_return = models.ForeignKey(
        CustomerReturn, on_delete=models.PROTECT, related_name="refund_parts"
    )
    kind = models.CharField(max_length=6, choices=ReturnPartKind.choices)
    source_payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="return_parts"
    )
    amount = _money()
    status = models.CharField(
        max_length=9, choices=ReturnPartStatus.choices, default=ReturnPartStatus.PENDING
    )
    refund_payment = models.OneToOneField(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="return_part"
    )
    credit = models.OneToOneField(
        OrderCredit, null=True, blank=True, on_delete=models.PROTECT, related_name="return_part"
    )
    drop_reason = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=ReturnPartKind.values), name="ord_returnpart_kind_valid"
            ),
            models.CheckConstraint(
                condition=Q(status__in=ReturnPartStatus.values), name="ord_returnpart_status_valid"
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0, amount__lt=MAX_MONEY), name="ord_returnpart_amount"
            ),
            models.CheckConstraint(
                condition=Q(kind="credit", source_payment__isnull=True)
                | (~Q(kind="credit") & Q(source_payment__isnull=False)),
                name="ord_returnpart_source",
            ),
            models.CheckConstraint(
                condition=~Q(status="completed")
                | Q(kind="credit")
                | Q(refund_payment__isnull=False),
                name="ord_returnpart_completed_paid",
            ),
            models.CheckConstraint(
                condition=~Q(kind="credit") | Q(refund_payment__isnull=True),
                name="ord_returnpart_credit_unpaid",
            ),
            models.CheckConstraint(
                condition=~Q(status="dropped") | Q(kind="paypal", drop_reason__regex=r"\S"),
                name="ord_returnpart_dropped",
            ),
            models.UniqueConstraint(
                "customer_return",
                "source_payment",
                condition=Q(source_payment__isnull=False),
                name="ord_returnpart_one_per_source",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} part {self.amount} of return {self.customer_return_id}"


# What a completed part really gave back: a PayPal part counts the refund row the gate booked
# (PayPal may have refunded another amount than asked), the others their own amount.
RETURN_PAID_BACK = Coalesce("refund_payment__amount", "amount")


class ReturnLineCost(models.Model):
    """Owner-only, like `OrderLineCost`, and append-only (trigger). The reversed revenue is not
    stored: it is worked out from the completed parts at read time, split by `value_weight`."""

    return_line = models.OneToOneField(
        CustomerReturnLine, on_delete=models.PROTECT, related_name="cost_row"
    )
    cost_reversed = models.DecimalField(max_digits=12, decimal_places=2)
    value_weight = models.DecimalField(max_digits=10, decimal_places=2)  # the line's `value`
    cost_mixed_vat = models.BooleanField(default=False)
    computed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(cost_reversed__gte=0, value_weight__gte=0),
                name="ord_returncost_ranges",
            ),
        ]

    def __str__(self) -> str:
        return f"cost of return line {self.return_line_id}"


from .models_cart import Cart, CartItem  # noqa: E402,F401  (the cart lives in its own module)
