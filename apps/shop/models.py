"""Shop settings data and DB constraints only. Rules live in services/ (writes) and selectors."""

import uuid
from decimal import Decimal

from django.db import models
from django.db.models import F, Func, Q, Value
from django.db.models.lookups import Exact
from django.utils import timezone

CAP_REGEX = r"^[0-9]{5}$"
VAT_REGEX = r"^[0-9]{11}$"
WHATSAPP_REGEX = r"^\+?[0-9]{8,15}$"
MIN_DEPOSIT_WHEN_B = Decimal("1.00")  # owner question 9 (default): PayPal cannot charge EUR 0


def logo_path(instance: models.Model, filename: str) -> str:
    return f"shop/logo/{uuid.uuid4()}.webp"


def default_tax_free_operators() -> list[str]:
    return ["Global Blue", "Planet"]


class RefusedDeposit(models.TextChoices):
    KEEP = "keep", "Keep"
    REFUND = "refund", "Refund"


# plan-005 order-limit bounds (service validation and DB CHECK use the same numbers).
AB_EXPIRY_MINUTES = (15, 120)
C_EXPIRY_HOURS = (1, 168)
MAX_OPEN_UNPAID = (1, 10)
MAX_LINE_QTY = (1, 99)
MAX_ORDER_UNITS = (1, 999)
RETURN_WINDOW_DB = (1, 365)  # plan-012, the column CHECK
RETURN_WINDOW_DAYS = (14, 365)  # what the owner may set: the law gives 14 days at least


class ShopSettings(models.Model):
    """The one settings row (id = 1, enforced by a CHECK). Each settings page has its own stamp,
    so saving Shipping never makes an open Payments form stale."""

    id = models.SmallIntegerField(primary_key=True, default=1)

    # Shop info
    shop_name = models.CharField(max_length=80, default="NR Gift Shop")
    legal_name = models.CharField(max_length=120, blank=True)
    vat_number = models.CharField(max_length=11, blank=True)
    address_street = models.CharField(max_length=150, blank=True)
    address_cap = models.CharField(max_length=5, blank=True)
    address_city = models.CharField(max_length=80, blank=True)
    address_province = models.CharField(max_length=2, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    opening_hours_it = models.CharField(max_length=500, blank=True)
    opening_hours_en = models.CharField(max_length=500, blank=True)
    logo = models.ImageField(upload_to=logo_path, max_length=200, null=True, blank=True)
    whatsapp = models.CharField(max_length=16, blank=True, default="")
    instagram_url = models.CharField(max_length=200, blank=True, default="")
    facebook_url = models.CharField(max_length=200, blank=True, default="")
    shop_info_updated_at = models.DateTimeField(default=timezone.now)

    # Shipping
    free_shipping_threshold = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, default=Decimal("60.00")
    )
    shipping_updated_at = models.DateTimeField(default=timezone.now)

    # Payments
    option_a_enabled = models.BooleanField(default=True)
    option_b_enabled = models.BooleanField(default=True)
    option_c_enabled = models.BooleanField(default=True)
    # plan-022: off = an order is confirmed only by the full online payment (no B / C)
    manual_confirm_enabled = models.BooleanField(default=True)
    deposit_pct = models.PositiveSmallIntegerField(default=30)
    deposit_min = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("10.00"))
    deposit_full_below = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    pay_later_limit = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("150.00")
    )
    purchase_rates_include_vat = models.BooleanField(default=True)
    # plan-005: order limits (a change applies to new orders only)
    ab_expiry_minutes = models.PositiveSmallIntegerField(default=30)
    c_expiry_hours = models.PositiveSmallIntegerField(default=48)
    max_open_unpaid = models.PositiveSmallIntegerField(default=3)
    max_line_qty = models.PositiveSmallIntegerField(default=10)
    max_order_units = models.PositiveSmallIntegerField(default=30)
    refused_deposit_default = models.CharField(
        max_length=6, choices=RefusedDeposit.choices, default=RefusedDeposit.KEEP
    )
    # plan-023: the Tax Free record on counter sales (information only, no VAT change)
    tax_free_min = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("70.01"))
    tax_free_operators = models.JSONField(default=default_tax_free_operators)
    # plan-012: how long after delivery a return may be asked for
    return_window_days = models.PositiveSmallIntegerField(default=30)
    payments_updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name_plural = "shop settings"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="shop_settings_singleton"),
            models.CheckConstraint(
                condition=Q(shop_name__regex=r"\S"), name="shop_settings_name_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(vat_number="") | Q(vat_number__regex=VAT_REGEX),
                name="shop_settings_vat_format",
            ),
            models.CheckConstraint(
                condition=Q(whatsapp="") | Q(whatsapp__regex=WHATSAPP_REGEX),
                name="shop_settings_whatsapp_format",
            ),
            models.CheckConstraint(
                condition=Q(address_cap="") | Q(address_cap__regex=CAP_REGEX),
                name="shop_settings_cap_format",
            ),
            models.CheckConstraint(
                condition=Q(address_province="") | Q(address_province__regex=r"^[A-Z]{2}$"),
                name="shop_settings_province_format",
            ),
            models.CheckConstraint(
                condition=Q(free_shipping_threshold__isnull=True)
                | Q(free_shipping_threshold__gt=0),
                name="shop_settings_free_threshold_positive",
            ),
            models.CheckConstraint(
                condition=Q(option_a_enabled=True)
                | Q(option_b_enabled=True)
                | Q(option_c_enabled=True),
                name="shop_settings_one_option_on",
            ),
            models.CheckConstraint(
                condition=Q(manual_confirm_enabled=True)
                | (Q(option_b_enabled=False) & Q(option_c_enabled=False)),
                name="shop_manual_confirm_options",
            ),
            models.CheckConstraint(
                condition=Q(tax_free_min__gte=0, tax_free_min__lt=10**8),
                name="shop_settings_tax_free_min",
            ),
            models.CheckConstraint(
                condition=Exact(
                    Func(
                        F("tax_free_operators"),
                        function="jsonb_typeof",
                        output_field=models.CharField(),
                    ),
                    Value("array"),
                ),
                name="shop_settings_tax_free_ops_array",
            ),
            models.CheckConstraint(
                condition=Q(deposit_pct__gte=0, deposit_pct__lte=100),
                name="shop_settings_deposit_pct_range",
            ),
            models.CheckConstraint(
                condition=Q(deposit_min__gte=0, deposit_min__lt=10**8),
                name="shop_settings_deposit_min_range",
            ),
            models.CheckConstraint(
                condition=Q(deposit_full_below__gte=0, deposit_full_below__lt=10**8),
                name="shop_settings_full_below_range",
            ),
            models.CheckConstraint(
                condition=Q(free_shipping_threshold__isnull=True)
                | Q(free_shipping_threshold__lt=10**8),
                name="shop_settings_free_threshold_max",
            ),
            models.CheckConstraint(
                condition=Q(pay_later_limit__gt=0, pay_later_limit__lt=10**8),
                name="shop_settings_pay_later_range",
            ),
            models.CheckConstraint(
                condition=Q(option_b_enabled=False) | Q(deposit_min__gte=MIN_DEPOSIT_WHEN_B),
                name="shop_settings_b_needs_deposit",
            ),
            models.CheckConstraint(
                condition=Q(
                    ab_expiry_minutes__gte=AB_EXPIRY_MINUTES[0],
                    ab_expiry_minutes__lte=AB_EXPIRY_MINUTES[1],
                ),
                name="shop_settings_ab_expiry_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    c_expiry_hours__gte=C_EXPIRY_HOURS[0], c_expiry_hours__lte=C_EXPIRY_HOURS[1]
                ),
                name="shop_settings_c_expiry_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    max_open_unpaid__gte=MAX_OPEN_UNPAID[0], max_open_unpaid__lte=MAX_OPEN_UNPAID[1]
                ),
                name="shop_settings_open_unpaid_range",
            ),
            models.CheckConstraint(
                condition=Q(max_line_qty__gte=MAX_LINE_QTY[0], max_line_qty__lte=MAX_LINE_QTY[1]),
                name="shop_settings_line_qty_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    max_order_units__gte=MAX_ORDER_UNITS[0],
                    max_order_units__lte=MAX_ORDER_UNITS[1],
                ),
                name="shop_settings_order_units_range",
            ),
            models.CheckConstraint(
                condition=Q(refused_deposit_default__in=["keep", "refund"]),
                name="shop_settings_refused_deposit_valid",
            ),
            models.CheckConstraint(
                condition=Q(
                    return_window_days__gte=RETURN_WINDOW_DB[0],
                    return_window_days__lte=RETURN_WINDOW_DB[1],
                ),
                name="shop_settings_return_window_range",
            ),
        ]

    def __str__(self) -> str:
        return "Shop settings"


class ShippingCode(models.TextChoices):
    STANDARD = "standard", "Standard"
    EXPRESS = "express", "Express"
    PICKUP = "pickup", "Pickup"


class Carrier(models.TextChoices):
    SENDCLOUD = "sendcloud", "Sendcloud"
    OWN_STAFF = "own_staff", "Own staff"
    NONE = "none", "None"


class ShippingMethod(models.Model):
    """The three fixed methods (rows are seeded; the owner edits fee, names, active, cut-off)."""

    code = models.CharField(max_length=10, choices=ShippingCode.choices, unique=True)
    name_it = models.CharField(max_length=60)
    name_en = models.CharField(max_length=60, blank=True)
    fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    cutoff_time = models.TimeField(null=True, blank=True)
    active = models.BooleanField(default=True)
    sort = models.PositiveSmallIntegerField(default=0)
    updated_at = models.DateTimeField(default=timezone.now)
    # plan-005, owner-only: what the shop pays the carrier (never shown to staff or customers)
    cost_to_shop = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    carrier = models.CharField(max_length=10, choices=Carrier.choices, default=Carrier.NONE)

    class Meta:
        ordering = ["sort", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(cost_to_shop__gte=0, cost_to_shop__lt=10**8),
                name="shop_method_cost_range",
            ),
            models.CheckConstraint(
                condition=Q(carrier__in=["sendcloud", "own_staff", "none"]),
                name="shop_method_carrier_valid",
            ),
            models.CheckConstraint(
                condition=Q(fee__gte=0, fee__lt=10**8), name="shop_method_fee_range"
            ),
            models.CheckConstraint(
                condition=Q(name_it__regex=r"\S"), name="shop_method_name_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(cutoff_time__isnull=True) | Q(code="express"),
                name="shop_method_cutoff_express_only",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class CapKind(models.TextChoices):
    EXPRESS = "express", "Express"
    COD = "cod", "Cash on delivery"


class CapZone(models.Model):
    """One postcode in the Express list or the cash-on-delivery list."""

    kind = models.CharField(max_length=10, choices=CapKind.choices)
    cap = models.CharField(max_length=5)

    class Meta:
        ordering = ["kind", "cap"]
        constraints = [
            models.UniqueConstraint(fields=["kind", "cap"], name="shop_capzone_unique"),
            models.CheckConstraint(condition=Q(cap__regex=CAP_REGEX), name="shop_capzone_format"),
            models.CheckConstraint(
                condition=Q(kind__in=["express", "cod"]), name="shop_capzone_kind"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind}:{self.cap}"
