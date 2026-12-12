"""The stock column of the products table (F7), registered from `PortalConfig.ready()`."""

from django.utils.translation import gettext_lazy as _

from apps.portal.catalogue import tables
from apps.stock.selectors.stock import annotate_product_stock


def register() -> None:
    """Available units over the product's variants + a Low / Sold out pill; owner and staff."""
    tables.register_column(
        tables.Column(
            "stock",
            _("Stock"),
            "portal/products/cells/stock.html",
            phone=True,
            annotate=annotate_product_stock,
        )
    )
