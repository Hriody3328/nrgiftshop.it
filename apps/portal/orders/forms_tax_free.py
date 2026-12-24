"""Shape checks for the Tax Free forms (plan-023). The service owns every rule (operator list,
number format, eligibility, the 7-day limit, who may correct)."""

from django import forms
from django.utils.translation import gettext_lazy as _


class TaxFreeAddForm(forms.Form):
    operator = forms.CharField(label=_("Operator"), max_length=40, strip=True)
    operator_other = forms.CharField(
        label=_("Operator name (only for Other)"), max_length=40, strip=True, required=False
    )
    form_number = forms.CharField(label=_("Form number"), max_length=40, strip=True)
    reason_choice = forms.CharField(label=_("Reason"), max_length=15, strip=True, required=False)


class TaxFreeStateForm(forms.Form):
    record_id = forms.IntegerField(min_value=1)
    to_state = forms.CharField(max_length=10, strip=True)
    expected_state = forms.CharField(max_length=10, strip=True)
    reason = forms.CharField(max_length=15, strip=True, required=False)
