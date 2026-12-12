from typing import Any

from allauth.account.adapter import get_adapter
from allauth.account.forms import LoginForm as AllauthLoginForm
from allauth.account.forms import ResetPasswordForm as AllauthResetPasswordForm
from django.utils.translation import gettext_lazy as _


class LoginForm(AllauthLoginForm):
    """allauth's login form, with a clear label on the one box for the email or the username."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["login"]
        field.label = _("Email or username")
        field.widget.attrs.update(
            {
                "placeholder": _("Email or username"),
                "autocomplete": "username",  # password managers fill the saved login name here
                "autocapitalize": "none",
                "spellcheck": "false",
            }
        )


class ResetPasswordForm(AllauthResetPasswordForm):
    """Public reset lookup by the user's own email only: an active account whose `User.email`
    matches. Stray allauth EmailAddress rows can never select an account."""

    def clean_email(self) -> str:
        from .models import User

        email = self.cleaned_data["email"].strip().lower()
        email = get_adapter().clean_email(email)
        self.users = list(User.objects.filter(email__iexact=email, is_active=True)[:1])
        return self.cleaned_data["email"]
