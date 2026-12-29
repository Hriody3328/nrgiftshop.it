"""Forms of the product screens. They parse and validate input; services own the rules.

Price fields exist only for the owner (`OwnerPriceMixin`): a staff form has no price field, so a
crafted POST cannot reach the service with one (the service checks the role as well, S1).
"""

from datetime import datetime
from decimal import Decimal
from itertools import product as product_of
from itertools import zip_longest
from typing import Any

from django import forms
from django.http import QueryDict
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.catalogue.errors import ValidationFailed
from apps.catalogue.models import (
    Category,
    Occasion,
    OptionValue,
    Product,
    ProductImage,
    Recipient,
    Variant,
)
from apps.catalogue.selectors import SORTS, STATUSES, TAGS
from apps.catalogue.services import options, prices

from ..option_presets import swatch_of

MAX_EXPORT_IDS = 500
PRICE_FIELDS = ("price", "compare_at_price")
_SPECIFIC_MONEY_ERRORS = (
    "Write decimals with a point, like 1240.00.",
    "This amount is too large.",
)
MAX_VALUES_TEXT = 5000


class MoneyField(forms.Field):
    """Shows `49.90`. Accepts `49.90`, `1,240.50`, and the Italian `49,90` / `1.240,50` too;
    the cleaned value is a Decimal (or None)."""

    widget = forms.TextInput

    def widget_attrs(self, widget: forms.Widget) -> dict[str, str]:
        attrs = super().widget_attrs(widget)
        attrs.update({"inputmode": "decimal", "autocomplete": "off", "maxlength": "14"})
        return attrs

    def prepare_value(self, value: Any) -> Any:
        if isinstance(value, Decimal):
            return f"{value:.2f}"  # English: 49.90
        return value

    def to_python(self, value: Any) -> Any:
        text = str(value).strip() if value not in self.empty_values else ""
        if not text:
            return None
        try:
            amount = prices.parse_money(text)
        except ValidationFailed as exc:
            message = next(iter(exc.errors.get("price", [])), "")
            if message in _SPECIFIC_MONEY_ERRORS:  # asks for a point / says "too large"
                raise forms.ValidationError(gettext(message)) from exc
            raise forms.ValidationError(_("Enter a valid amount, like 49.90.")) from exc
        return amount


class OwnerPriceMixin:
    """Adds price / compare-at fields for the owner only; everyone else gets neither."""

    fields: dict[str, forms.Field]

    def init_price_fields(self, *, owner: bool, present: bool = True) -> None:
        if owner and present:
            self.fields["price"] = MoneyField(label=_("Price (€)"), required=False)
            self.fields["compare_at_price"] = MoneyField(
                label=_("Old price (€)"),
                required=False,
                help_text=_("Shown crossed out. Must be higher than the price."),
            )

    def price_changes(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = getattr(self, "cleaned_data", {})
        return {k: cleaned.get(k) for k in PRICE_FIELDS if k in self.fields}


def add_service_errors(form: forms.Form, errors: dict[str, list[str]], fallback: list[str]) -> None:
    """Show service validation errors next to their fields (others on top of the form)."""
    for name, messages in errors.items():
        target = name if name in form.fields else None
        for message in messages:
            form.add_error(target, gettext(message))
    if not errors:
        for message in fallback:
            form.add_error(None, gettext(message))


class ProductForm(OwnerPriceMixin, forms.Form):
    name_it = forms.CharField(label=_("Name"), max_length=160)
    name_en = forms.CharField(label=_("Name"), max_length=160, required=False)
    short_it = forms.CharField(label=_("Short text"), max_length=300, required=False)
    short_en = forms.CharField(label=_("Short text"), max_length=300, required=False)
    description_it = forms.CharField(
        label=_("Description"), required=False, widget=forms.Textarea(attrs={"rows": 5})
    )
    description_en = forms.CharField(
        label=_("Description"), required=False, widget=forms.Textarea(attrs={"rows": 5})
    )
    contents_it = forms.CharField(
        label=_("Contents"),
        required=False,
        help_text=_("One item per line."),
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    contents_en = forms.CharField(
        label=_("Contents"),
        required=False,
        help_text=_("One item per line."),
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    origin_it = forms.CharField(label=_("Origin"), max_length=120, required=False)
    origin_en = forms.CharField(label=_("Origin"), max_length=120, required=False)
    category = forms.ModelChoiceField(
        Category.objects.all(), label=_("Category"), empty_label=_("Choose a category")
    )
    occasions = forms.ModelMultipleChoiceField(
        Occasion.objects.all(),
        label=_("Occasions"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    recipients = forms.ModelMultipleChoiceField(
        Recipient.objects.all(),
        label=_("Recipients"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    is_new = forms.BooleanField(label=_("Tag: New"), required=False)
    is_bestseller_pin = forms.BooleanField(label=_("Tag: Bestseller (pinned)"), required=False)
    returnable = forms.TypedChoiceField(
        label=_("Can be returned"),
        choices=[("1", _("Yes")), ("0", _("No"))],
        coerce=lambda v: v == "1",
        widget=forms.RadioSelect,
    )
    loaded_at = forms.CharField(widget=forms.HiddenInput, required=False)
    # Which variant the form showed and when it was last saved (single-variant products only)
    variant_id = forms.CharField(widget=forms.HiddenInput, required=False)
    variant_loaded_at = forms.CharField(widget=forms.HiddenInput, required=False)
    sku = forms.CharField(
        label=_("SKU"),
        max_length=32,
        required=False,
        help_text=_("Leave empty for an automatic code."),
    )
    weight_g = forms.IntegerField(
        label=_("Weight (g)"),
        min_value=0,
        max_value=1_000_000,
        required=False,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )

    TEXT_FIELDS = (
        "name_it",
        "name_en",
        "short_it",
        "short_en",
        "description_it",
        "description_en",
        "contents_it",
        "contents_en",
        "origin_it",
        "origin_en",
    )

    def __init__(
        self,
        *args: Any,
        owner: bool,
        single_variant: bool = True,
        editing: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.editing = editing
        self.single_variant = single_variant
        if not single_variant:
            del self.fields["sku"], self.fields["weight_g"]
        self.init_price_fields(owner=owner, present=single_variant)
        if owner and editing:  # only the owner may change a slug (a link people may have shared)
            help_text = _("Changing a slug breaks links that were already shared.")
            for name in ("slug_it", "slug_en"):
                self.fields[name] = forms.CharField(
                    label=_("Web address (IT)") if name == "slug_it" else _("Web address (EN)"),
                    max_length=160,
                    required=False,
                    help_text=help_text,
                )
        # The fields sit in several page columns, outside the <form> element: bind them to it.
        for field in self.fields.values():
            field.widget.attrs["form"] = "product-form"

    @staticmethod
    def initial_for(product: Product, default: Variant | None, *, single_variant: bool) -> dict:
        initial: dict[str, Any] = {
            name: getattr(product, name) for name in (*ProductForm.TEXT_FIELDS, "category")
        }
        initial.update(
            occasions=[o.pk for o in product.occasions.all()],
            recipients=[r.pk for r in product.recipients.all()],
            is_new=product.is_new,
            is_bestseller_pin=product.is_bestseller_pin,
            returnable="1" if product.returnable else "0",
            loaded_at=product.updated_at.isoformat(),
            slug_it=product.slug_it,
            slug_en=product.slug_en,
        )
        if single_variant and default is not None:
            initial.update(
                variant_id=default.pk,
                variant_loaded_at=default.updated_at.isoformat(),
                sku=default.sku,
                weight_g=default.weight_g,
                price=default.price,
                compare_at_price=default.compare_at_price,
            )
        return initial

    def clean_loaded_at(self) -> datetime | None:
        raw = self.cleaned_data.get("loaded_at", "")
        if not raw:
            if self.editing:
                raise forms.ValidationError(_("Reload the page and try again."))
            return None
        try:
            value = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise forms.ValidationError(_("Reload the page and try again.")) from exc
        if value.tzinfo is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value

    def clean_variant_id(self) -> int | None:
        raw = self.cleaned_data.get("variant_id", "")
        if not raw:
            return None
        if not raw.isdigit() or len(raw) > 9:
            raise forms.ValidationError(_("Reload the page and try again."))
        return int(raw)

    def clean_variant_loaded_at(self) -> datetime | None:
        raw = self.cleaned_data.get("variant_loaded_at", "")
        if not raw:
            return None
        try:
            value = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise forms.ValidationError(_("Reload the page and try again.")) from exc
        if value.tzinfo is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value

    def product_changes(self) -> dict[str, Any]:
        """Keyword arguments for `products.update_product` (without `loaded_at`)."""
        c = self.cleaned_data
        changes: dict[str, Any] = {name: c[name] for name in self.TEXT_FIELDS}
        changes.update(
            category=c["category"],
            occasions=list(c["occasions"]),
            recipients=list(c["recipients"]),
            is_new=c["is_new"],
            is_bestseller_pin=c["is_bestseller_pin"],
            returnable=c["returnable"],
        )
        for slug in ("slug_it", "slug_en"):
            if c.get(slug):  # blank = leave it alone
                changes[slug] = c[slug]
        return changes

    def variant_changes(self) -> dict[str, Any]:
        """Keyword arguments for `variants.update_variant` (single-variant products)."""
        if not self.single_variant:
            return {}
        changes: dict[str, Any] = {"weight_g": self.cleaned_data.get("weight_g") or 0}
        if self.cleaned_data.get("sku"):
            changes["sku"] = self.cleaned_data["sku"]
        changes.update(self.price_changes())
        return changes

    def create_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for `products.create_product`."""
        c = self.cleaned_data
        kwargs = {name: c[name] for name in self.TEXT_FIELDS if name != "name_it"} | {
            "is_new": c["is_new"],
            "is_bestseller_pin": c["is_bestseller_pin"],
            "returnable": c["returnable"],
        }
        return {
            **kwargs,
            "category": c["category"],
            "name_it": c["name_it"],
            "occasions": list(c["occasions"]),
            "recipients": list(c["recipients"]),
            "sku": c.get("sku") or "",
            "weight_g": c.get("weight_g") or 0,
            "price": c.get("price"),
            "compare_at_price": c.get("compare_at_price"),
        }


class PreviewForm(forms.Form):
    """Loose form for the live card preview: unsaved values, every field optional."""

    name_it = forms.CharField(required=False)
    name_en = forms.CharField(required=False)
    category = forms.ModelChoiceField(Category.objects.all(), required=False)
    is_new = forms.BooleanField(required=False)
    is_bestseller_pin = forms.BooleanField(required=False)
    price = MoneyField(required=False)
    compare_at_price = MoneyField(required=False)


class VariantForm(OwnerPriceMixin, forms.Form):
    """Add / edit one variant. Option value fields appear for the options the product has."""

    sku = forms.CharField(
        label=_("SKU"),
        max_length=32,
        required=False,
        help_text=_("Leave empty for an automatic code."),
    )
    weight_g = forms.IntegerField(
        label=_("Weight (g)"),
        min_value=0,
        max_value=1_000_000,
        required=False,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )
    low_stock_threshold = forms.IntegerField(
        label=_("Low-stock warning at"),
        min_value=0,
        max_value=100_000,
        required=False,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )
    image = forms.ModelChoiceField(ProductImage.objects.none(), required=False)
    active = forms.BooleanField(label=_("Active"), required=False)
    # When the page was loaded: a variant saved since then must not be overwritten by this form.
    loaded_at = forms.CharField(widget=forms.HiddenInput, required=False)

    def clean_loaded_at(self) -> datetime | None:
        raw = self.cleaned_data.get("loaded_at", "")
        if not raw:
            return None
        try:
            value = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise forms.ValidationError(_("Reload the page and try again.")) from exc
        if value.tzinfo is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value

    def __init__(self, *args: Any, product: Product, owner: bool, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.product = product
        self.option_fields: list[str] = []
        for option in product.options.all():
            name = f"value{option.position}"
            field = forms.ModelChoiceField(
                OptionValue.objects.filter(option_id=option.pk),
                label=option.name_en or option.name_it,  # the portal shows English (D0012)
                empty_label=None,
            )
            field.label_from_instance = _english_value  # type: ignore[method-assign,assignment]
            self.fields[name] = field
            self.option_fields.append(name)
        self.fields["image"].queryset = ProductImage.objects.filter(product_id=product.pk)  # type: ignore[attr-defined]
        self.init_price_fields(owner=owner)
        self.order_fields([*self.option_fields, *self.fields.keys()])

    @staticmethod
    def initial_for(variant: Variant) -> dict[str, Any]:
        return {
            "value1": variant.value1_id,
            "value2": variant.value2_id,
            "sku": variant.sku,
            "weight_g": variant.weight_g,
            "low_stock_threshold": variant.low_stock_threshold,
            "image": variant.image_id,
            "active": variant.active,
            "loaded_at": variant.updated_at.isoformat(),
            "price": variant.price,
            "compare_at_price": variant.compare_at_price,
        }

    def value_groups(self) -> list[dict[str, Any]]:
        """The dialog's value chips: per option its names and its values (IT, EN, colour dot)."""
        groups = []
        for option in self.product.options.all():
            name = f"value{option.position}"
            chosen = str(self[name].value() or "")
            groups.append(
                {
                    "field": self[name],
                    "it": option.name_it,
                    "en": option.name_en or option.name_it,
                    "values": [
                        {
                            "pk": v.pk,
                            "it": v.value_it,
                            "en": _english_value(v),
                            "swatch": swatch_of(v.value_it),
                            "checked": str(v.pk) == chosen,
                        }
                        for v in option.values.all()
                    ],
                }
            )
        return groups

    @staticmethod
    def free_values(product: Product) -> dict[str, int]:
        """The first combination that has no variant yet (empty when every one has)."""
        options_ = list(product.options.all())
        taken = {(v.value1_id, v.value2_id) for v in product.variants.all()}
        for combo in product_of(*(option.values.all() for option in options_)):
            ids = {f"value{o.position}": v.pk for o, v in zip(options_, combo, strict=True)}
            if (ids.get("value1"), ids.get("value2")) not in taken:
                return ids
        return {}

    def all_taken(self) -> bool:
        return not self.free_values(self.product)

    def variant_kwargs(self) -> dict[str, Any]:
        c = self.cleaned_data
        threshold = c.get("low_stock_threshold")
        kwargs: dict[str, Any] = {
            "weight_g": c.get("weight_g") or 0,
            "low_stock_threshold": 3 if threshold is None else threshold,
            "image": c.get("image"),
        }
        for name in self.option_fields:
            kwargs[name] = c[name]
        if c.get("sku"):
            kwargs["sku"] = c["sku"]
        kwargs.update(self.price_changes())
        return kwargs


def _english_value(value: OptionValue) -> str:
    return value.value_en or value.value_it


def _small_id(raw: str) -> int | None:
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) < 10 else None


class OptionForm(forms.Form):
    """New option: name plus its values. The dialog sends one `value_it` / `value_en` pair per row;
    the text form (comma or line separated, `Rosso=Red` for EN) is used when no row is sent."""

    name_it = forms.CharField(label=_("Option name (IT)"), max_length=60)
    name_en = forms.CharField(label=_("Option name (EN)"), max_length=60, required=False)
    values = forms.CharField(
        label=_("Values"),
        help_text=_("Separate with commas. Add English after =, like Rosso=Red."),
        max_length=MAX_VALUES_TEXT,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    values_en = forms.CharField(
        label=_("Values (EN)"),
        help_text=_("English names in the same order, separated with commas."),
        max_length=MAX_VALUES_TEXT,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._rows = self._sent_rows()
        self.fields["values"].required = self._rows is None

    def _sent_rows(self) -> list[options.ValueRow] | None:
        """The filled (id, IT, EN) rows, or None when the request has no rows at all. An existing
        value keeps its row even when its text was cleared: that is an error, not a removal."""
        if not isinstance(self.data, QueryDict) or "value_it" not in self.data:
            return None
        fields = (self.data.getlist(name) for name in ("value_id", "value_it", "value_en"))
        rows = [
            (_small_id(pk), it.strip(), en.strip())
            for pk, it, en in zip_longest(*fields, fillvalue="")
        ]
        return [row for row in rows if any(row)]

    @property
    def rows(self) -> list[options.ValueRow]:
        return self._rows or []

    def known_ids(self) -> set[int]:
        """The values the edit dialog was opened with."""
        sent = self.data.getlist("known") if isinstance(self.data, QueryDict) else []
        return {pk for raw in sent if (pk := _small_id(raw)) is not None}

    def _check_rows(self, rows: list[options.ValueRow]) -> None:
        if any(len(text) > 60 for _pk, it, en in rows for text in (it, en)):
            self.add_error("values", _("A value can have at most 60 characters."))
        if any(not it for _pk, it, _en in rows):
            self.add_error("values", _("Every value needs its Italian name."))

    @staticmethod
    def _chunks(text: str) -> list[str]:
        return text.replace("\n", ",").split(",")

    def clean_values(self) -> str:
        text = self.cleaned_data["values"]
        for chunk in self._chunks(text):
            it, _sep, en = chunk.partition("=")
            if len(it.strip()) > 60 or len(en.strip()) > 60:
                raise forms.ValidationError(_("A value can have at most 60 characters."))
        return text

    def clean_values_en(self) -> str:
        text = self.cleaned_data["values_en"]
        if any(len(chunk.strip()) > 60 for chunk in self._chunks(text)):
            raise forms.ValidationError(_("A value can have at most 60 characters."))
        return text

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if self._rows is not None:
            self._check_rows(self._rows)
        elif "values" in cleaned and "values_en" in cleaned:
            n_it = len(self._italian())
            n_en = len(self._english())
            if n_en > n_it:
                self.add_error(
                    "values_en",
                    _("There are more English names (%(en)d) than Italian values (%(it)d).")
                    % {"en": n_en, "it": n_it},
                )
        return cleaned

    def _italian(self) -> list[tuple[str, str]]:
        pairs = []
        for chunk in self._chunks(self.cleaned_data["values"]):
            it, _sep, en = chunk.partition("=")
            if it.strip():
                pairs.append((it.strip(), en.strip()))
        return pairs

    def _english(self) -> list[str]:
        """The English list, by position. Empty items keep their place (`Red, , Green`)."""
        text = self.cleaned_data.get("values_en", "")
        if not text.strip():
            return []
        names = [chunk.strip() for chunk in self._chunks(text)]
        while names and not names[-1]:
            names.pop()
        return names

    def value_pairs(self) -> list[tuple[str, str]]:
        """(IT, EN) per value. `Rosso=Red` in the Italian list wins over the English list."""
        if self._rows is not None:
            return [(it, en) for _pk, it, en in self._rows]
        english = self._english()
        return [
            (it, en or (english[i] if i < len(english) else ""))
            for i, (it, en) in enumerate(self._italian())
        ]


class OptionRenameForm(forms.Form):
    name_it = forms.CharField(max_length=60)
    name_en = forms.CharField(max_length=60, required=False)


class ValueForm(forms.Form):
    value_it = forms.CharField(max_length=60)
    value_en = forms.CharField(max_length=60, required=False)


class ImageForm(forms.Form):
    image = forms.FileField(allow_empty_file=True)
    alt_it = forms.CharField(max_length=200, required=False)
    alt_en = forms.CharField(max_length=200, required=False)


class AltForm(forms.Form):
    alt_it = forms.CharField(max_length=200, required=False)
    alt_en = forms.CharField(max_length=200, required=False)


class ProductFilterForm(forms.Form):
    """The GET filters of the list, the export and the bulk screens. Bad values are ignored."""

    q = forms.CharField(required=False, max_length=100)
    cat = forms.IntegerField(required=False, min_value=1)
    status = forms.ChoiceField(required=False, choices=[(s, s) for s in STATUSES])
    tag = forms.ChoiceField(required=False, choices=[(t, t) for t in TAGS])
    sort = forms.ChoiceField(required=False, choices=[(s, s) for s in SORTS])
    view = forms.ChoiceField(required=False, choices=[("table", "table"), ("site", "site")])

    def values(self) -> dict[str, Any]:
        """Always safe to use: an invalid field counts as 'no filter'."""
        self.is_valid()
        data = {k: v for k, v in self.cleaned_data.items() if v not in (None, "")}
        return {"sort": "name", **data}

    def selector_kwargs(self) -> dict[str, Any]:
        v = self.values()
        return {
            "q": v.get("q", ""),
            "category": v.get("cat"),
            "status": v.get("status", ""),
            "tag": v.get("tag", ""),
        }

    def has_filters(self) -> bool:
        v = self.values()
        return any(k in v for k in ("q", "cat", "status", "tag"))


def parse_ids(raw: list[str], *, limit: int) -> list[int]:
    """Ids from repeated fields and / or comma lists. ValueError for junk, OverflowError if
    there are more than `limit`."""
    ids: list[int] = []
    for chunk in raw:
        for part in chunk.replace(" ", "").split(","):
            if not part:
                continue
            if not part.isdigit() or len(part) > 9:
                raise ValueError("Invalid id.")
            ids.append(int(part))
    unique = list(dict.fromkeys(ids))
    if len(unique) > limit:
        raise OverflowError(limit)
    return unique


class BulkPriceForm(forms.Form):
    mode = forms.ChoiceField(
        label=_("Change"),
        choices=[
            ("set", _("Set the price to")),
            ("pct", _("Change by percent (±%)")),
            ("amount", _("Change by amount (± €)")),
        ],
    )
    value = MoneyField(label=_("Value"), required=True)
    clear_compare_at = forms.BooleanField(
        label=_("Remove old (crossed-out) prices"), required=False
    )
    token = forms.CharField(required=False, widget=forms.HiddenInput)
