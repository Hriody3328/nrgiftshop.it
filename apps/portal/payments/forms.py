"""Forms of the money screens. They check shape only; the payments / orders services own the
rules (owner only, amount limits, reason fit, the review flag)."""

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.orders.services.ledger import RefundCode
from apps.payments.services.refunds import PORTAL_REASONS
from apps.portal.catalogue.forms.products import MoneyField


class GuardForm(forms.Form):
    """The hidden money-panel guards every money form carries (plan-008 R1, S04): what the page
    showed (`expected_*`) and a one-time key rendered fresh on every GET. All are required: a
    POST without them is refused here, before any service call."""

    expected_balance = forms.DecimalField(max_digits=12, decimal_places=2)
    expected_paid = forms.DecimalField(max_digits=12, decimal_places=2)
    form_key = forms.UUIDField()


class RowGuardForm(GuardForm):
    """Refund and reversal rows also carry what was left of the payment row."""

    expected_row_left = forms.DecimalField(max_digits=12, decimal_places=2)


class RefundForm(RowGuardForm):
    capture = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    amount = MoneyField(label=_("Amount (EUR)"))
    reason = forms.ChoiceField(choices=[(r, r) for r in PORTAL_REASONS], label=_("Reason"))
    note = forms.CharField(max_length=300, required=False, label=_("Note"))


class CreditForm(GuardForm):
    amount = MoneyField(label=_("Amount (EUR)"))
    reason = forms.CharField(max_length=300, label=_("Reason"))


class ManualRefundForm(RowGuardForm):
    payment = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    amount = MoneyField(label=_("Amount (EUR)"))
    reason_code = forms.ChoiceField(choices=[(c.value, c.value) for c in RefundCode])
    reason = forms.CharField(max_length=300, label=_("Reason"))


class ReverseForm(RowGuardForm):
    payment = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    amount = MoneyField(label=_("Amount (EUR)"))
    reason = forms.CharField(max_length=300, label=_("Reason"))


class ClearReviewForm(forms.Form):
    reason = forms.CharField(max_length=300, label=_("Reason"))
    # the id of the newest flag event the page showed: another flag since then (even one with the
    # same code) refuses the clear, nothing written
    expected_flag_event_id = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


class ClassifyForm(forms.Form):
    payment = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    reason = forms.CharField(max_length=300, label=_("Reason"))


class ReleaseUnknownForm(forms.Form):
    refund_attempt = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
