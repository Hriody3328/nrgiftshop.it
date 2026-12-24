"""Shape checks for the order screens. Forms only parse and bound the input; every business rule
(who may, in which status, how much) stays in the `apps.orders` / `apps.fulfilment` services."""

from dataclasses import dataclass
from urllib.parse import urlencode

from django import forms
from django.http import QueryDict
from django.utils.translation import gettext_lazy as _

from apps.orders import portal_selectors as ps
from apps.portal.stock.forms import clean_q

REASON_MAX = 300
CARRIER_DELIVERED = "carrier_delivered"  # a portal-side filter (fulfilment data, not in `ps`)


@dataclass(frozen=True)
class ListQuery:
    """The list's GET parameters, cleaned: unknown tabs / filters fall back to the defaults."""

    tab: str = "all"
    filters: tuple[str, ...] = ()
    method: str = ""
    channel: str = ""
    pm: str = ""  # counter sales only: the payment method (cash / card_terminal / bank_transfer)
    tf: bool = False  # counter sales only: the sales that carry a live Tax Free record
    q: str = ""
    page: str = ""

    @classmethod
    def from_get(cls, get: QueryDict) -> "ListQuery":
        tab = get.get("tab", "all")
        keys = tuple(
            dict.fromkeys(f for f in get.getlist("f") if f in ps.FILTERS or f == CARRIER_DELIVERED)
        )
        method = get.get("m", "")
        channel = get.get("ch", "")
        channel = channel if channel in ps.CHANNELS else ""
        q = clean_q(get.get("q"))
        page = get.get("page", "")
        if channel == "store":
            # a sale has no status tabs, delivery or online-order filters: only the payment method
            pm = get.get("pm", "")
            return cls(
                channel=channel,
                pm=pm if pm in ps.PAY_METHODS else "",
                tf=get.get("tf", "") == "1",
                q=q,
                page=page,
            )
        return cls(
            tab=tab if tab in ps.TABS else "all",
            filters=keys,
            method=method if method in ps.METHODS else "",
            channel=channel,
            q=q,
            page=page,
        )

    @property
    def is_store(self) -> bool:
        return self.channel == "store"

    @property
    def core_filters(self) -> tuple[str, ...]:
        """The filters `ps.order_list` knows (the carrier-delivered one is applied by the view)."""
        return tuple(f for f in self.filters if f != CARRIER_DELIVERED)

    @property
    def carrier_delivered(self) -> bool:
        return CARRIER_DELIVERED in self.filters

    @property
    def has_filters(self) -> bool:
        return bool(self.filters or self.method or self.pm or self.tf or self.q)

    def params(self, **extra: str | None) -> list[tuple[str, str]]:
        """The query as (key, value) pairs; `extra` overrides `tab` / `q` / `page` (None drops)."""
        values = {"tab": self.tab if self.tab != "all" else "", "q": self.q, "page": ""}
        for key, value in extra.items():
            values[key] = value or ""
        pairs = [(k, v) for k, v in values.items() if v]
        pairs += [("f", f) for f in self.filters]
        if self.method:
            pairs.append(("m", self.method))
        if self.channel:
            pairs.append(("ch", self.channel))
        if self.pm:
            pairs.append(("pm", self.pm))
        if self.tf:
            pairs.append(("tf", "1"))
        return pairs

    def url(self, base: str, **extra: str | None) -> str:
        pairs = self.params(**extra)
        return f"{base}?{urlencode(pairs)}" if pairs else base


class _Base(forms.Form):
    """Strips text; an empty required field is reported with one shared message."""

    error_messages = {"required": _("This field is required.")}


class ReasonForm(_Base):
    reason = forms.CharField(max_length=REASON_MAX, strip=True)


class NoteForm(_Base):
    note = forms.CharField(max_length=REASON_MAX, strip=True, required=False)


class ShipForm(_Base):
    carrier = forms.CharField(max_length=20, strip=True, required=False)
    tracking_number = forms.CharField(max_length=60, strip=True, required=False)


class RetrackForm(ShipForm):
    reason = forms.CharField(max_length=REASON_MAX, strip=True)
    expected_shipment_id = forms.IntegerField(min_value=0)  # 0: the screen showed no shipment


class WeightForm(_Base):
    weight_g = forms.IntegerField(required=False, error_messages={"invalid": _("Enter a number.")})


class LabelRefForm(_Base):
    """The shipment the screen showed (it must still be the live one of this order)."""

    shipment_id = forms.IntegerField(min_value=1)
    reason = forms.CharField(max_length=200, strip=True, required=False)


class PinForm(_Base):
    pin = forms.CharField(max_length=12, strip=True, required=False)


class CollectForm(PinForm):
    """Collect & deliver. The method is checked by the service (never PayPal); `amount` is the
    balance the page showed and the service refuses anything else."""

    method = forms.CharField(max_length=20, strip=True)
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    reference = forms.CharField(max_length=60, strip=True, required=False)


class PayForm(_Base):
    method = forms.CharField(max_length=20, strip=True)
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    reference = forms.CharField(max_length=60, strip=True, required=False)
    expected_balance = forms.DecimalField(max_digits=10, decimal_places=2)


class RefuseForm(ReasonForm):
    deposit = forms.ChoiceField(
        choices=[("", ""), ("keep", "keep"), ("refund", "refund")], required=False
    )


class OwnerForm(_Base):
    """The re-auth-gated confirm page. `form_key` is the one-time key kept in the session;
    `expected_status` (and `expected_paid` / `expected_pin_version` where they apply) is what the
    page showed; a replay with other values is refused."""

    reason = forms.CharField(max_length=REASON_MAX, strip=True, required=False)
    form_key = forms.CharField(max_length=40, strip=True, required=False)
    expected_status = forms.CharField(max_length=20, required=False)
    expected_paid = forms.DecimalField(max_digits=10, decimal_places=2, required=False)
    expected_pin_version = forms.IntegerField(min_value=0, max_value=32767, required=False)
    note = forms.CharField(max_length=REASON_MAX, strip=True, required=False)
    deposit = forms.ChoiceField(
        choices=[("", ""), ("keep", "keep"), ("refund", "refund")], required=False
    )
