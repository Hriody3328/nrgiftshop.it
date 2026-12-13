"""Low-stock alerts (F12). The rule and the queries live in `selectors.stock` (one definition,
`rules.stock_state`); this module is the name plan-008 and the digest job import."""

from .stock import LowRow, low_stock, low_stock_count

__all__ = ["LowRow", "low_stock", "low_stock_count"]
