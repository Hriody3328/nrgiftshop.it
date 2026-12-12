"""Read-only stock queries. Rules for every module here:

- Selectors never write.
- Public selectors (staff may see the result) return `.values()` rows or frozen dataclasses, never
  model instances, and never select a cost column (S2, H6). The cost-bearing twins are named
  `*_with_cost` and are called only when `rules.can_see_*` says the viewer may see money.

This file holds the small column helpers the selector modules share.
"""

from typing import Any

from django.db.models import CharField, F, OuterRef, QuerySet, Subquery, Value
from django.db.models.functions import Coalesce, NullIf

from apps.catalogue.models import ProductImage

# What a values() selector returns: a queryset of dicts (sliceable, countable, no instances).
Rows = QuerySet[Any, Any]

# Variant option labels (two optional values, both languages).
LABEL_COLUMNS: dict[str, Any] = {
    "v1_it": F("value1__value_it"),
    "v1_en": F("value1__value_en"),
    "v2_it": F("value2__value_it"),
    "v2_en": F("value2__value_en"),
}


def thumb_subquery(product_ref: str = "product_id") -> Subquery:
    """Path of the first photo thumb of the product (empty when it has none)."""
    first = ProductImage.objects.filter(product_id=OuterRef(product_ref)).order_by("sort", "id")
    return Subquery(first.values("thumb")[:1])


def person_name(path: str) -> Any:
    """Display name of a user reached through `path` (full name, else email)."""
    return Coalesce(
        NullIf(F(f"{path}__full_name"), Value("")),
        F(f"{path}__email"),
        output_field=CharField(),
    )
