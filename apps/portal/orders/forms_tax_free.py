"""Shape checks for the Tax Free forms (plan-023). The service owns every rule (operator list,
number format, eligibility, the 7-day limit, who may correct)."""

from django import forms


class TaxFreeAddForm(forms.Form):
    operator = forms.CharField(max_length=40, strip=True)
    operator_other = forms.CharField(max_length=40, strip=True, required=False)
    form_number = forms.CharField(max_length=40, strip=True)
    reason_choice = forms.CharField(max_length=15, strip=True, required=False)


class TaxFreeStateForm(forms.Form):
    record_id = forms.IntegerField(min_value=1)
    to_state = forms.CharField(max_length=10, strip=True)
    expected_state = forms.CharField(max_length=10, strip=True)
    reason = forms.CharField(max_length=15, strip=True, required=False)
