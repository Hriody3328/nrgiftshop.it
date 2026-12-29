"""The product table as data (open / closed): later plans append a column, the view stays as is.

plan-004 appends `stock`, plan-010 appends `offer price` with `register_column(...)`. A column
names the cell template (`{% include column.template %}` with `row` in the context), the roles
that see it, an optional sort key and an optional queryset annotation.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from django.db.models import QuerySet
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Role
from apps.audit.models import ActivityLog
from apps.catalogue.models import Product, Variant
from apps.catalogue.selectors import ProductCard
from apps.core.money import format_eur

ALL = (Role.OWNER, Role.STAFF)


@dataclass(frozen=True)
class Column:
    key: str
    label: str | Promise
    template: str
    roles: tuple[str, ...] = ALL
    sort: str = ""  # selector sort key (ascending); the descending key is "-" + sort
    main: bool = False  # the first cell: thumbnail and name; also the whole phone row
    phone: bool = False  # shown on phone as its own line (the others are folded into `main`)
    annotate: Callable[[QuerySet[Product]], QuerySet[Product]] | None = None
    # one call per page for ALL its products (never per row): returns product id -> cell data,
    # which the cell template reads as `row.extra.<key>`
    prefetch: Callable[[Sequence[Product]], dict[int, Any]] | None = None

    def visible_to(self, role: str) -> bool:
        return role in self.roles


_COLUMNS: list[Column] = [
    Column("name", _("Product"), "portal/products/cells/name.html", sort="name", main=True),
    Column("category", _("Category"), "portal/products/cells/category.html"),
    Column("price", _("Price"), "portal/products/cells/price.html", sort="price"),
    Column("variants", _("Variants"), "portal/products/cells/variants.html"),
    Column("status", _("Status"), "portal/products/cells/status.html"),
]


def register_column(column: Column, *, before: str = "status") -> None:
    """Add a column before the column `before` (at the end if that key is unknown)."""
    if any(c.key == column.key for c in _COLUMNS):
        return
    index = next((i for i, c in enumerate(_COLUMNS) if c.key == before), len(_COLUMNS))
    _COLUMNS.insert(index, column)


def columns_for(role: str) -> list[Column]:
    return [c for c in _COLUMNS if c.visible_to(role)]


def annotate(qs: QuerySet[Product], columns: Sequence[Column]) -> QuerySet[Product]:
    for column in columns:
        if column.annotate is not None:
            qs = column.annotate(qs)
    return qs


@dataclass(frozen=True)
class Row:
    """One product line of the list: the product, its card data and its default variant."""

    product: Product
    card: ProductCard
    default: Variant | None
    extra: dict[str, Any] = field(default_factory=dict)  # column key -> prefetched cell data


def build_rows(
    products: Sequence[Product],
    cards: Sequence[ProductCard],
    columns: Sequence[Column] = (),
) -> list[Row]:
    fetched = {c.key: c.prefetch(products) for c in columns if c.prefetch is not None}
    rows = []
    for product, card in zip(products, cards, strict=True):
        variants = list(product.variants.all())  # prefetched by selectors.product_list
        default = next((v for v in variants if v.is_default), variants[0] if variants else None)
        extra = {key: data.get(product.pk) for key, data in fetched.items()}
        rows.append(Row(product, card, default, extra))
    return rows


def sort_links(sort: str, column: Column) -> tuple[str, str]:
    """(next sort key, state) for a sortable header: the first click sorts ascending."""
    if not column.sort:
        return "", ""
    if sort == column.sort:
        return f"-{column.sort}", "ascending"
    if sort == f"-{column.sort}":
        return column.sort, "descending"
    return column.sort, "none"


# --- History text -----------------------------------------------------------

_SIMPLE = {
    "catalogue.product_created": _("Product created"),
    "catalogue.product_activated": _("Product put online"),
    "catalogue.product_deactivated": _("Product taken offline"),
    "catalogue.product_duplicated": _("Product duplicated"),
    "catalogue.variant_created": _("Variant created"),
    "catalogue.variant_activated": _("Variant activated"),
    "catalogue.variant_deactivated": _("Variant deactivated"),
    "catalogue.variant_deleted": _("Variant deleted"),
    "catalogue.image_added": _("Photo added"),
    "catalogue.image_removed": _("Photo removed"),
    "catalogue.option_added": _("Option added"),
    "catalogue.option_removed": _("Option removed"),
    "catalogue.option_updated": _("Option changed"),
    "catalogue.value_added": _("Option value added"),
    "catalogue.value_renamed": _("Option value renamed"),
    "catalogue.value_moved": _("Option value moved"),
    "catalogue.value_removed": _("Option value removed"),
    "catalogue.image_updated": _("Photo text changed"),
    "catalogue.image_moved": _("Photo moved"),
}


def _euro(value: Any) -> str:
    if value in (None, ""):
        return str(_("none"))
    return format_eur(value)


_PRICE_SOURCES = {
    "product": _("product page"),
    "stock_card": _("stock card"),
    "copy": _("copied product"),
}


def _price_source(data: dict[str, Any]) -> str:
    """ " · from ..." of a price change (plan-029). A bulk change already says "(bulk)"; rows
    logged before the source was recorded, and unknown sources, say nothing."""
    source = data.get("source")
    if not isinstance(source, dict):
        return ""
    kind = source.get("kind")
    if not isinstance(kind, str):
        return ""
    if kind == "purchase" and source.get("ref"):
        what = str(_("purchase %(number)s")) % {"number": source["ref"]}
    elif kind in _PRICE_SOURCES:
        what = str(_PRICE_SOURCES[kind])
    else:
        return ""
    return " · " + str(_("from %(source)s")) % {"source": what}


def describe_activity(entry: ActivityLog) -> str:
    """One translated line for a log row (ids, SKUs, prices and field names only)."""
    data: dict[str, Any] = entry.data or {}
    action = entry.action
    sku = f" {data['sku']}" if data.get("sku") else ""
    if action == "catalogue.price_changed":
        text = str(_("Price%(sku)s: %(old)s → %(new)s")) % {
            "sku": sku,
            "old": _euro(data.get("old")),
            "new": _euro(data.get("new")),
        }
        if data.get("compare_at_old") != data.get("compare_at_new"):
            text += "; " + str(_("old price %(old)s → %(new)s")) % {
                "old": _euro(data.get("compare_at_old")),
                "new": _euro(data.get("compare_at_new")),
            }
        if data.get("bulk"):
            text += " " + str(_("(bulk)"))
        return text + _price_source(data)
    if action in ("catalogue.product_updated", "catalogue.variant_updated"):
        fields = ", ".join(str(f) for f in data.get("fields", []))
        if action == "catalogue.product_updated":
            what = str(_("Product changed"))
        else:
            what = str(_("Variant%(sku)s changed")) % {"sku": sku}
        return f"{what}: {fields}" if fields else what
    base = str(_SIMPLE[action]) if action in _SIMPLE else action
    return f"{base}{sku}" if "variant" in action and sku else base


def action_title(action: str) -> str:
    """The name of a catalogue action, without its details."""
    return str(_SIMPLE[action]) if action in _SIMPLE else action


def actor_label(entry: ActivityLog) -> str:
    actor = entry.actor
    if actor is None:
        return str(_("System"))
    return actor.full_name or str(actor.role).capitalize()
