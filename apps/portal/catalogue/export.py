"""The products export as a sheet (plan-025 WP5a). The rows come from
`catalogue.selectors.export_rows`; no cost column, staff may download it."""

from collections.abc import Iterable, Sequence
from typing import Any

from apps.catalogue.selectors import EXPORT_HEADER
from apps.core.xlsx_export import Col, Kind, Sheet, Table

SHEET_NAME = "Products"

# (kind, width) per column of EXPORT_HEADER, in the same order.
_FORMATS: tuple[tuple[Kind, int], ...] = (
    ("text", 18),  # SKU
    ("text", 36),  # Product
    ("text", 22),  # Category
    ("text", 20),  # Option 1
    ("text", 20),  # Option 2
    ("money", 12),  # Price
    ("money", 13),  # Compare at
    ("int", 11),  # Weight g
    ("bool", 10),  # Default
    ("bool", 15),  # Variant active
    ("bool", 16),  # Product active
)

PRODUCT_COLUMNS = tuple(
    Col(header, kind, width) for header, (kind, width) in zip(EXPORT_HEADER, _FORMATS, strict=True)
)


def products_sheet(rows: Iterable[Sequence[Any]]) -> Sheet:
    return Sheet(SHEET_NAME, [Table(PRODUCT_COLUMNS, list(rows))])
