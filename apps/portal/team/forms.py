"""Forms of the Users screens. They check shape only; `apps.accounts` team services own the
rules (uniqueness, role and last-owner checks, the edit token). No password field exists (A2)."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User


def _text(**attrs: str) -> forms.TextInput:
    return forms.TextInput(attrs={"autocomplete": "off", **attrs})


class ProfileForm(forms.Form):
    """Name and login name: the part shared by New staff and Edit. There is no language field:
    the portal is English only (owner, 2026-12-21)."""

    full_name = forms.CharField(
        label=_("Full name"), max_length=150, widget=_text(autocomplete="name")
    )
    username = forms.CharField(
        label=_("Username (optional)"),
        max_length=30,
        required=False,
        widget=_text(autocapitalize="off", spellcheck="false"),
        help_text=_(
            "3-30 letters, digits, dots, dashes or underscores; it starts with a letter or digit."
        ),
    )

    def clean_full_name(self) -> str:
        return self.cleaned_data["full_name"].strip()

    def clean_username(self) -> str | None:
        return self.cleaned_data.get("username", "").strip() or None


def _email_field(**kwargs: Any) -> forms.EmailField:
    return forms.EmailField(
        label=_("Email"),
        max_length=254,
        widget=forms.EmailInput(
            attrs={"autocomplete": "off", "autocapitalize": "off", "spellcheck": "false"}
        ),
        **kwargs,
    )


class NewStaffForm(ProfileForm):
    email = _email_field(help_text=_("An invite link is emailed to this address."))
    field_order = ["full_name", "email", "username"]


class EditUserForm(ProfileForm):
    """Edit one owner or staff user. The email field exists only for staff (owners' email is
    read-only here); `token` is the edit fingerprint the service compares under a lock."""

    token = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args: Any, target: User, email_editable: bool, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.target = target
        self.email_editable = email_editable
        if email_editable:
            self.fields["email"] = _email_field()
            self.order_fields(["full_name", "email", "username", "token"])

    def service_kwargs(self) -> dict[str, Any]:
        data = self.cleaned_data
        return {
            "expected_token": data["token"],
            "full_name": data["full_name"],
            "username": data["username"],
            "language": self.target.language,  # unchanged: staff are spoken to in English
            "email": data["email"] if self.email_editable else None,
        }
