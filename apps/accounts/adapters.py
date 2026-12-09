from allauth.account.adapter import DefaultAccountAdapter
from django.http import HttpRequest


class ClosedAccountAdapter(DefaultAccountAdapter):
    """Public signup is closed until plan-007; internal users are created by the owner."""

    def is_open_for_signup(self, request: HttpRequest) -> bool:
        return False
