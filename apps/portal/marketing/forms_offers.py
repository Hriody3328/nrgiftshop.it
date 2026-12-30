"""Shape checks and the product blocks of the Offers form (plan-010 F1, A16, A18).

The form posts no JS state. Scalar fields go through `OfferForm`; the lines come from the block
fields, parsed here: `products` (one id per block, in order; a block is removed by un-ticking its
"keep" box, so its id is not posted), `p<id>_type`, `p<id>_value`, and per variant `v<id>_on`,
`v<id>_qty`. Every business rule (price rules, stock, overlaps, locks, stale guard) stays in
`apps.marketing.services.offers`; its messages go back on the fields and blocks (`put_errors`).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

from django import forms
from django.http import QueryDict
from django.utils.translation import gettext_lazy as _

from apps.catalogue.models import Product, Variant
from apps.marketing import offer_rules
from apps.marketing.offer_models import MAX_DISCOUNT_VALUE
from apps.marketing.offer_selectors import (
    STATUSES,
    DetailLine,
    OfferDetail,
    PickProduct,
    pick_products,
)
from apps.marketing.services.offers import LineInput, OfferInput
from apps.portal.stock.forms import clean_q

from .texts import translate

DT_FORMATS = ["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"]
DT_WIDGET = "%Y-%m-%dT%H:%M"
MAX_PRODUCTS = 100
# A18: Django refuses a POST with more than DATA_UPLOAD_MAX_NUMBER_FIELDS (1000) fields. The form
# posts ~25 fixed fields, 3 per product block (id, type, value) and at most 2 per variant (on, qty);
# the budget below counts a little more of each and keeps ~100 fields of margin.
FIELDS_BUDGET = 900
FIELDS_FIXED = 40
FIELDS_PER_BLOCK = 4
FIELDS_PER_VARIANT = 2
MAX_VARIANTS_HINT = (FIELDS_BUDGET - FIELDS_FIXED - FIELDS_PER_BLOCK * MAX_PRODUCTS) // (
    FIELDS_PER_VARIANT
)
TYPES = (
    ("pct", _("% off")),
    ("amount", _("€ off")),
    ("fixed", _("Fixed price")),
)
TYPE_KEYS = frozenset(k for k, _label in TYPES)


@dataclass(frozen=True)
class ListQuery:
    """The list's GET parameters, cleaned: an unknown status is "all", a junk page is page 1."""

    q: str = ""
    status: str = ""
    page: str = ""

    @classmethod
    def from_get(cls, get: QueryDict) -> "ListQuery":
        status = get.get("status", "")
        return cls(
            q=clean_q(get.get("q")),
            status=status if status in STATUSES else "",
            page=get.get("page", ""),
        )

    @property
    def has_filters(self) -> bool:
        return bool(self.q or self.status)

    def url(self, base: str, **extra: str | None) -> str:
        values = {"q": self.q, "status": self.status, "page": ""}
        for key, value in extra.items():
            values[key] = value or ""
        return f"{base}?{urlencode([(k, v) for k, v in values.items() if v])}"


# --- the product blocks ---------------------------------------------------------------------------
@dataclass
class VariantRow:
    variant_id: int
    label: str
    sku: str
    price: Decimal
    available: int
    on: bool = False
    qty: str = ""
    offer_price: Decimal | None = None
    used: int = 0  # reserved + sold: such a line cannot be removed (OF22)
    inactive: bool = False  # the variant is off / unpriced now; its offer line is kept as it is
    label_en: str = ""  # what the portal shows (D0012)
    errors: list[str] = field(default_factory=list)

    @property
    def locked(self) -> bool:
        return self.used > 0


@dataclass
class Block:
    product_id: int
    name: str
    category: str
    type: str = "pct"
    value: str = ""
    rows: list[VariantRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    title: str = ""  # the English name, for the portal (D0012); `name` is the shop's Italian one
    thumb_url: str = ""

    @property
    def can_remove(self) -> bool:
        return not any(r.locked for r in self.rows)

    @property
    def selected(self) -> int:
        return sum(1 for r in self.rows if r.on)


def is_digits(text: str) -> bool:
    """A short run of ASCII digits (`str.isdigit` also accepts "²" and long runs break `int`)."""
    return text.isascii() and text.isdigit() and len(text) <= 12


def fields_used(products: int, variants: int) -> int:
    """How many fields the form posts for this many product blocks and variant rows."""
    return FIELDS_FIXED + FIELDS_PER_BLOCK * products + FIELDS_PER_VARIANT * variants


def over_budget(products: int, variants: int) -> bool:
    return products > MAX_PRODUCTS or fields_used(products, variants) > FIELDS_BUDGET


def parse_value(raw: str) -> Decimal | None:
    """The discount value typed in a block (a comma works); None when it is not a number."""
    text = (raw or "").strip().replace(",", ".")
    try:
        value = Decimal(text).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() and 0 < value < MAX_DISCOUNT_VALUE else None


def _shown(value: Decimal) -> str:
    return format(value.normalize(), "f")


def price_rows(block: Block) -> None:
    """Fill each row's offer price from the block's type and value (None when it does not apply:
    no valid value, or not below the normal price, OF3)."""
    value = parse_value(block.value)
    for row in block.rows:
        row.offer_price = None
        if (
            value is None
            or block.type not in TYPE_KEYS
            or offer_rules.value_problem(block.type, value)
        ):
            continue
        offered = offer_rules.offer_price(row.price, block.type, value)
        if offer_rules.usable(row.price, offered):
            row.offer_price = offered


def load_catalog(
    product_ids: list[int], include_variant_ids: Iterable[int] = ()
) -> dict[int, PickProduct]:
    """Product id -> its active, priced variants with the free stock (4 queries in all), plus the
    named variants (an offer's existing lines) even when they are inactive."""
    if not product_ids:
        return {}
    found = pick_products(
        Product.objects.filter(pk__in=product_ids).order_by("name_it", "id"),
        include_variant_ids=include_variant_ids,
    )
    return {p.product_id: p for p in found}


def _rows_of(pick: PickProduct, existing: dict[int, DetailLine]) -> list[VariantRow]:
    rows = [
        VariantRow(
            v.variant_id,
            v.label,
            v.sku,
            v.price,
            v.available,
            used=(existing[v.variant_id].reserved + existing[v.variant_id].sold)
            if v.variant_id in existing
            else 0,
            inactive=v.inactive,
            label_en=v.label_en,
        )
        for v in pick.variants
    ]
    known = {r.variant_id for r in rows}
    for ln in existing.values():  # a line whose variant left the picker (inactive / no price)
        if ln.product_id == pick.product_id and ln.variant_id not in known:
            rows.append(
                VariantRow(
                    ln.variant_id,
                    ln.variant_label,
                    ln.sku,
                    ln.price or Decimal("0.00"),
                    0,
                    used=ln.reserved + ln.sold,
                    inactive=True,
                    label_en=ln.variant_label_en,
                )
            )
    return rows


def blocks_for_new_products(product_ids: list[int], exclude: set[int] | None = None) -> list[Block]:
    """Fresh blocks for "Add": every variant with stock is on, qty = the stock, nothing typed."""
    skip = exclude or set()
    ids = [p for p in dict.fromkeys(product_ids) if p not in skip]
    catalog = load_catalog(ids)
    blocks: list[Block] = []
    for pid in ids:
        pick = catalog.get(pid)
        if pick is None or not pick.variants:
            continue
        block = Block(
            pid, pick.name, pick.category_name, rows=_rows_of(pick, {}),
            title=pick.name_en, thumb_url=pick.thumb_url,
        )  # fmt: skip
        for row in block.rows:
            row.on = row.available > 0
            row.qty = str(row.available) if row.available > 0 else ""
        blocks.append(block)
    return blocks


def blocks_from_detail(detail: OfferDetail) -> list[Block]:
    """The Edit page's first blocks: one per product of the offer, its lines switched on."""
    by_product: dict[int, list[DetailLine]] = {}
    for ln in detail.lines:
        by_product.setdefault(ln.product_id, []).append(ln)
    catalog = load_catalog(list(by_product), [ln.variant_id for ln in detail.lines])
    blocks: list[Block] = []
    for pid, lines in by_product.items():
        pick = catalog.get(pid)
        existing = {ln.variant_id: ln for ln in lines}
        name = lines[0].product_name
        if pick is None:
            pick = PickProduct(pid, name, "", (), name_en=lines[0].product_name_en)
        block = Block(
            pid, name, pick.category_name,
            type=lines[0].discount_type, value=_shown(lines[0].value),
            rows=_rows_of(pick, existing), title=pick.name_en, thumb_url=pick.thumb_url,
        )  # fmt: skip
        for row in block.rows:
            ln = existing.get(row.variant_id)
            if ln is not None:
                row.on, row.qty = True, str(ln.offer_qty)
        price_rows(block)
        blocks.append(block)
    return blocks


def blocks_from_input(lines: tuple[LineInput, ...]) -> list[Block]:
    """Duplicate: the source offer's lines as blocks (qty capped to the stock now)."""
    owner = dict(
        Variant.objects.filter(pk__in=[ln.variant_id for ln in lines]).values_list(
            "pk", "product_id"
        )
    )
    by_product: dict[int, list[LineInput]] = {}
    for ln in lines:
        if ln.variant_id in owner:
            by_product.setdefault(owner[ln.variant_id], []).append(ln)
    catalog = load_catalog(list(by_product))
    blocks: list[Block] = []
    for pid, picked in by_product.items():
        pick = catalog.get(pid)
        if pick is None or not pick.variants:
            continue
        block = Block(
            pid, pick.name, pick.category_name,
            type=picked[0].discount_type, value=_shown(picked[0].value),
            rows=_rows_of(pick, {}), title=pick.name_en, thumb_url=pick.thumb_url,
        )  # fmt: skip
        wanted = {ln.variant_id: ln for ln in picked}
        for row in block.rows:
            ln = wanted.get(row.variant_id)
            if ln is not None and row.available > 0:  # no stock left: it cannot be saved, leave off
                row.on = True
                row.qty = str(min(ln.offer_qty, row.available))
        price_rows(block)
        blocks.append(block)
    return blocks


def posted_product_ids(post: QueryDict) -> list[int]:
    """The product ids of the blocks that are kept, in order. A removed block un-ticks its
    "keep" box, so its id is not posted and the block is gone (and can be added again)."""
    ids: list[int] = []
    for raw in post.getlist("products"):
        if is_digits(raw) and int(raw) not in ids:
            ids.append(int(raw))
    return ids


def blocks_from_post(post: QueryDict, detail: OfferDetail | None = None) -> list[Block]:
    """The blocks as posted (typed values kept, removed blocks dropped). `detail` supplies the
    used counts of an offer that is being edited. At most MAX_PRODUCTS are read; the caller
    refuses a form with more (`posted_product_ids`)."""
    ids = posted_product_ids(post)[:MAX_PRODUCTS]
    existing: dict[int, DetailLine] = {ln.variant_id: ln for ln in detail.lines} if detail else {}
    catalog = load_catalog(ids, list(existing))
    blocks: list[Block] = []
    for pid in ids:
        own = {v: ln for v, ln in existing.items() if ln.product_id == pid}
        pick = catalog.get(pid)
        if pick is None:
            if not own:
                continue
            first = next(iter(own.values()))
            pick = PickProduct(pid, first.product_name, "", (), name_en=first.product_name_en)
        kind = post.get(f"p{pid}_type", "pct")
        block = Block(
            pid, pick.name, pick.category_name,
            type=kind if kind in TYPE_KEYS else "pct",
            value=post.get(f"p{pid}_value", "").strip()[:20],
            rows=_rows_of(pick, own), title=pick.name_en, thumb_url=pick.thumb_url,
        )  # fmt: skip
        for row in block.rows:
            row.on = bool(post.get(f"v{row.variant_id}_on"))
            row.qty = post.get(f"v{row.variant_id}_qty", "").strip()[:12]
        price_rows(block)
        blocks.append(block)
    return blocks


def lines_of(blocks: list[Block]) -> tuple[tuple[LineInput, ...], bool]:
    """The service lines of the switched-on rows, and whether every typed value could be read.
    A row or block that cannot be read gets its error here (nothing is sent to the service)."""
    out: list[LineInput] = []
    clean = True
    for block in blocks:
        value = parse_value(block.value)
        for row in block.rows:
            if not row.on:
                continue
            if value is None:
                if str(_("Enter a valid amount.")) not in block.errors:
                    block.errors.append(str(_("Enter a valid amount.")))
                clean = False
                continue
            qty_text = row.qty
            if not (qty_text.isascii() and qty_text.isdigit() and 0 < int(qty_text) < 2**31):
                row.errors.append(str(_("Enter a whole number of 1 or more.")))
                clean = False
                continue
            out.append(LineInput(row.variant_id, block.type, value, int(qty_text)))
    return tuple(out), clean


def attach_errors(blocks: list[Block], errors: dict[str, list[str]]) -> list[str]:
    """Put the service's line messages on their block / row. Returns the ones that fit nowhere
    (shown above the products)."""
    left: list[str] = []
    by_row = {row.variant_id: row for b in blocks for row in b.rows}
    by_block = {b.product_id: b for b in blocks}
    for name, messages in errors.items():
        if name in OfferForm.base_fields:  # `put_errors` shows those next to their field
            continue
        text = [translate(m) for m in messages]
        target: Any = None
        if name.startswith("v") and name.endswith(("_on", "_qty")):
            target = by_row.get(_id_of(name))
        elif name.startswith("p") and name.endswith("_value"):
            target = by_block.get(_id_of(name))
        if target is not None:
            target.errors.extend(text)
        else:
            left.extend(text)
    return left


def _id_of(name: str) -> int:
    digits = name[1:].split("_", 1)[0]
    return int(digits) if digits.isdigit() else -1


# --- the form -------------------------------------------------------------------------------------
OFFER_FIELDS = ("title_it", "title_en", "subtitle_it", "subtitle_en", "slug")


class OfferForm(forms.Form):
    """The owner's New / Edit form. Text fields are lenient here: the service refuses bad values
    with a message per field."""

    title_it = forms.CharField(
        required=False, max_length=120, label=_("Title (Italian)"),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )  # fmt: skip
    title_en = forms.CharField(
        required=False, max_length=120, label=_("Title (English)"),
        help_text=_("Empty: the Italian title."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )  # fmt: skip
    subtitle_it = forms.CharField(
        required=False, max_length=160, label=_("Subtitle (Italian)"),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )  # fmt: skip
    subtitle_en = forms.CharField(
        required=False, max_length=160, label=_("Subtitle (English)"),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )  # fmt: skip
    slug = forms.CharField(
        required=False, max_length=60, label=_("Slug"),
        help_text=_("Used in the shop link. Empty: made from the title."),
        widget=forms.TextInput(
            attrs={"autocapitalize": "none", "autocomplete": "off", "spellcheck": "false"}
        ),
    )  # fmt: skip
    starts_at = forms.DateTimeField(
        required=False, input_formats=DT_FORMATS, label=_("Starts"),
        help_text=_("Empty: now (Italian time)."),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_WIDGET),
    )  # fmt: skip
    ends_at = forms.DateTimeField(
        required=False, input_formats=DT_FORMATS, label=_("Ends"),
        help_text=_("Italian time. The offer stops by itself."),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_WIDGET),
    )  # fmt: skip
    priority = forms.IntegerField(
        required=False, min_value=-32768, max_value=32767, label=_("Priority"),
        help_text=_("Higher first on the home page strip. Empty: 0."),
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )  # fmt: skip
    max_qty_per_order = forms.IntegerField(
        required=False, min_value=1, max_value=2**31 - 1, label=_("Most units per order"),
        help_text=_(
            "Per variant. Units above it cost the normal price. Empty: no limit. Tip: for a small "
            "offer qty, set a max per order so one unpaid order cannot hold the whole offer."
        ),
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "min": "1"}),
    )  # fmt: skip
    hide_when_sold_out = forms.BooleanField(
        required=False, label=_("Hide the product from the shop when its offer qty is sold out")
    )
    banner_desktop = forms.FileField(
        required=False, label=_("Shop banner, wide"),
        help_text=_("Optional. Shown from 768 px. Without an image a styled card is shown."),
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )  # fmt: skip
    banner_mobile = forms.FileField(
        required=False, label=_("Shop banner, phone"),
        help_text=_("Optional. 4:3 works best."),
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )  # fmt: skip
    remove_banner_desktop = forms.BooleanField(required=False, label=_("Remove"))
    remove_banner_mobile = forms.BooleanField(required=False, label=_("Remove"))
    loaded_at = forms.CharField(required=False, max_length=64, widget=forms.HiddenInput)
    issued = forms.CharField(required=False, max_length=400, widget=forms.HiddenInput)

    def __init__(self, *args: Any, locked: tuple[str, ...] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in locked:  # OF22: shown but not editable (a browser then does not post them)
            if name in self.fields:
                self.fields[name].widget.attrs["disabled"] = True

    def to_input(self, lines: tuple[LineInput, ...]) -> OfferInput:
        """Valid form + the parsed lines -> the service input. `starts_at` None means "now" on
        create and "keep" on edit; a blank priority is 0."""
        cd = self.cleaned_data
        return OfferInput(
            title_it=cd["title_it"],
            title_en=cd["title_en"],
            subtitle_it=cd["subtitle_it"],
            subtitle_en=cd["subtitle_en"],
            slug=cd["slug"],
            starts_at=cd["starts_at"],
            ends_at=cd["ends_at"],
            priority=cd["priority"] if cd["priority"] is not None else 0,
            max_qty_per_order=cd["max_qty_per_order"],
            hide_when_sold_out=cd["hide_when_sold_out"],
            lines=lines,
            banner_desktop=cd["banner_desktop"] or None,
            banner_mobile=cd["banner_mobile"] or None,
            remove_banner_desktop=cd["remove_banner_desktop"],
            remove_banner_mobile=cd["remove_banner_mobile"],
        )

    def loaded_at_value(self) -> datetime | None:
        """The `loaded_at` stamp the page carried (None when missing or not an ISO time)."""
        try:
            stamp = datetime.fromisoformat(self.cleaned_data.get("loaded_at", ""))
        except ValueError:
            return None
        return stamp if stamp.tzinfo is not None else None

    def put_errors(self, errors: dict[str, list[str]]) -> None:
        """Show the service's messages on their fields (the ones for lines are handled by
        `attach_errors`; an unknown field goes on top)."""
        for name, messages in errors.items():
            if name in self.fields:
                for message in messages:
                    self.add_error(name, translate(message))


class ConfirmForm(forms.Form):
    issued = forms.CharField(required=False, max_length=400)
