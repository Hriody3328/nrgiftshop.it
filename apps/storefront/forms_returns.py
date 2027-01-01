"""The customer's return request (plan-012 slice B): the SHAPE of the post only. What may be
returned, how many and until when is decided by `apps.orders.services.returns_customer`."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.orders.models import ReturnReason
from apps.orders.return_selectors import ReturnableLine
from apps.orders.services.returns import NOTE_MAX, LineAsk

REASONS = (
    (ReturnReason.CHANGED_MIND, _("I changed my mind")),
    (ReturnReason.DAMAGED, _("It arrived damaged")),
    (ReturnReason.WRONG_ITEM, _("It is not what I ordered")),
    (ReturnReason.OTHER, _("Another reason")),
)


class ReturnRequestForm(forms.Form):
    entry_key = forms.UUIDField()
    reason = forms.ChoiceField(choices=REASONS, error_messages={"required": _("Choose a reason.")})
    note = forms.CharField(
        max_length=NOTE_MAX,
        required=False,
        error_messages={"max_length": _("This text is too long.")},
    )

    def __init__(self, *args: Any, lines: list[ReturnableLine], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.lines = [ln for ln in lines if ln.left and ln.returnable]
        for ln in self.lines:
            self.fields[f"qty_{ln.order_line_id}"] = forms.TypedChoiceField(
                choices=[(n, str(n)) for n in range(ln.left + 1)],
                coerce=int,
                empty_value=0,
                required=False,
                error_messages={"invalid_choice": _("Choose how many from the list.")},
            )

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        wrong = any(name.startswith("qty_") for name in self.errors)
        if not wrong and not self._asks(data):
            self.add_error(None, _("Choose at least one item to return."))
        return data

    def _asks(self, data: dict[str, Any]) -> list[LineAsk]:
        picked = [(ln.order_line_id, data.get(f"qty_{ln.order_line_id}") or 0) for ln in self.lines]
        return [LineAsk(pk, qty) for pk, qty in picked if qty]

    def asks(self) -> list[LineAsk]:
        return self._asks(self.cleaned_data)
