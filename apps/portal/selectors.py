from apps.accounts.models import User

from .models import PortalPreference

# Allowed values per key, and the default used when nothing (valid) is stored.
PER_PAGE_CHOICES = ("20", "30", "50", "100", "500")  # rows per page on portal lists, in menu order
REGISTRY: dict[str, frozenset[str]] = {
    "products.view": frozenset({"table", "site"}),
    "products.per_page": frozenset(PER_PAGE_CHOICES),
    "stock.per_page": frozenset(PER_PAGE_CHOICES),
    "orders.per_page": frozenset(PER_PAGE_CHOICES),
    "purchases.per_page": frozenset(PER_PAGE_CHOICES),
    "purchase_returns.per_page": frozenset(PER_PAGE_CHOICES),
    "suppliers.per_page": frozenset(PER_PAGE_CHOICES),
    "adjustments.per_page": frozenset(PER_PAGE_CHOICES),
    "damaged.per_page": frozenset(PER_PAGE_CHOICES),
    "coupons.per_page": frozenset(PER_PAGE_CHOICES),
    "customers.per_page": frozenset(PER_PAGE_CHOICES),
    "offers.per_page": frozenset(PER_PAGE_CHOICES),
    "products.edit_layout": frozenset(
        {"page", "form"}
    ),  # edit screen: shop-page look or plain form
}
DEFAULTS: dict[str, str] = {
    "products.view": "table",
    "products.per_page": "20",
    "stock.per_page": "20",
    "orders.per_page": "20",
    "purchases.per_page": "20",
    "purchase_returns.per_page": "20",
    "suppliers.per_page": "20",
    "adjustments.per_page": "20",
    "damaged.per_page": "20",
    "coupons.per_page": "20",
    "customers.per_page": "20",
    "offers.per_page": "20",
    "products.edit_layout": "page",
}


def get_preference(user: User, key: str) -> str:
    """Stored value for `key`, or the registry default (also when the stored value is invalid)."""
    default = DEFAULTS[key]
    value = (
        PortalPreference.objects.filter(user=user, key=key).values_list("value", flat=True).first()
    )
    return value if value in REGISTRY[key] else default
