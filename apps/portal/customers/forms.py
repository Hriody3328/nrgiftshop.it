"""Shape checks for the Customers pages. Business rules stay in `apps.orders.services.verified`."""

from dataclasses import dataclass
from urllib.parse import urlencode

from django import forms
from django.http import QueryDict
from django.utils.translation import gettext_lazy as _

from apps.orders.customer_list_selectors import LEVELS
from apps.portal.stock.forms import clean_q


@dataclass(frozen=True)
class ListQuery:
    """The list's GET parameters, cleaned: an unknown level is "all", a junk page is page 1."""

    q: str = ""
    level: str = ""
    page: str = ""

    @classmethod
    def from_get(cls, get: QueryDict) -> "ListQuery":
        level = get.get("level", "")
        return cls(
            q=clean_q(get.get("q")),
            level=level if level in LEVELS else "",
            page=get.get("page", ""),
        )

    @property
    def has_filters(self) -> bool:
        return bool(self.q or self.level)

    def url(self, base: str, **extra: str | None) -> str:
        """`base` with the query; `extra` overrides `level` / `page` (None or "" drops the key)."""
        values = {"q": self.q, "level": self.level, "page": ""}
        for key, value in extra.items():
            values[key] = value or ""
        pairs = [(k, v) for k, v in values.items() if v]
        return f"{base}?{urlencode(pairs)}" if pairs else base


class VerifiedForm(forms.Form):
    """The owner's Mark / Remove Verified confirm page: a reason and the signed issue time."""

    error_messages = {"required": _("This field is required.")}
    reason = forms.CharField(strip=True, required=False)  # no max_length: the service cuts to 200
    issued = forms.CharField(max_length=400, required=False)

    def clean_reason(self) -> str:
        return self.cleaned_data["reason"].replace("\x00", "").strip()
