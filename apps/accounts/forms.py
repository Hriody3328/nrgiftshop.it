from typing import Any

from allauth.account.forms import LoginForm as AllauthLoginForm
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
