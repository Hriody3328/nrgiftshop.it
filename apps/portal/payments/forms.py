"""Forms of the money screens. They check shape only; the payments / orders services own the
rules (owner only, amount limits, reason fit, the review flag)."""

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.payments.services.refunds import PORTAL_REASONS
from apps.portal.catalogue.forms.products import MoneyField


class RefundForm(forms.Form):
    capture = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    amount = MoneyField(label=_("Amount (EUR)"))
    reason = forms.ChoiceField(choices=[(r, r) for r in PORTAL_REASONS], label=_("Reason"))
    note = forms.CharField(max_length=300, required=False, label=_("Note"))


class ClearReviewForm(forms.Form):
    reason = forms.CharField(max_length=300, label=_("Reason"))


class ClassifyForm(forms.Form):
    payment = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    reason = forms.CharField(max_length=300, label=_("Reason"))


class ReleaseUnknownForm(forms.Form):
    refund_attempt = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
