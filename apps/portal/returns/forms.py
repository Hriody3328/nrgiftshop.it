"""Shape checks of the return forms. Every rule (quantities left, window, roles, lengths, status)
stays in `apps.orders`."""

import re
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.http import QueryDict

from apps.portal.catalogue.forms.products import MoneyField

_ALLOC_FIELD = re.compile(r"alloc_(\d{1,17})")
_QTY_FIELD = re.compile(r"qty_(\d{1,17})")
_NUMBER = re.compile(r"\d{1,6}")


class NewReturnForm(forms.Form):
    entry_key = forms.UUIDField()
    order = forms.CharField(max_length=40)
    reason = forms.CharField(max_length=40, required=False)
    note = forms.CharField(required=False)
    exception_reason = forms.CharField(required=False)


def _number(raw: str) -> int | None:
    raw = raw.strip()
    if not raw:
        return 0
    return int(raw) if _NUMBER.fullmatch(raw) else None


def read_quantities(post: QueryDict) -> tuple[dict[int, int], set[int]]:
    """`qty_<order line id>` fields: ({line id: units above 0}, line ids that are no number)."""
    asked: dict[int, int] = {}
    bad: set[int] = set()
    for key in post:
        match = _QTY_FIELD.fullmatch(key)
        if not match:
            continue
        line_id = int(match.group(1))
        value = _number(post[key])
        if value is None:
            bad.add(line_id)
        elif value:
            asked[line_id] = value
    return asked, bad


def read_counts(
    post: QueryDict, line_ids: list[int]
) -> tuple[dict[int, tuple[int, int]], set[int]]:
    """`restock_<id>` / `damaged_<id>` of every return line: ({id: (back, damaged)}, bad ids).
    An empty box is 0; a line whose fields are missing is left out (the service refuses that)."""
    counts: dict[int, tuple[int, int]] = {}
    bad: set[int] = set()
    for line_id in line_ids:
        back_key, damaged_key = f"restock_{line_id}", f"damaged_{line_id}"
        if back_key not in post or damaged_key not in post:
            continue
        back, damaged = _number(post[back_key]), _number(post[damaged_key])
        if back is None or damaged is None:
            bad.add(line_id)
        else:
            counts[line_id] = (back, damaged)
    return counts, bad


class RefundForm(forms.Form):
    """The refund of a received return. `expected_*` and `form_key` are what the page showed and
    its one-time key; `apps.orders` checks all of them again under the order lock."""

    form_key = forms.UUIDField()
    expected_paid = forms.DecimalField(max_digits=12, decimal_places=2)
    expected_goods_value = forms.DecimalField(max_digits=12, decimal_places=2)
    total = MoneyField()
    shipping = forms.BooleanField(required=False)
    adjust_reason = forms.CharField(required=False)
    note = forms.CharField(required=False)


def read_allocations(post: QueryDict) -> tuple[dict[int, Decimal], set[int]]:
    """`alloc_<payment id>` fields: ({payment id: amount}, ids that are no amount). An empty box
    is left out."""
    out: dict[int, Decimal] = {}
    bad: set[int] = set()
    for key in post:
        match = _ALLOC_FIELD.fullmatch(key)
        if not match:
            continue
        try:
            amount = MoneyField(required=False).clean(post[key])
        except ValidationError:
            bad.add(int(match.group(1)))
            continue
        if amount is not None:
            out[int(match.group(1))] = amount
    return out, bad
