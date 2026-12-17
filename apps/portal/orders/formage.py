"""How old a re-auth-gated form may be (plan-008 fix rounds 1 and 2).

allauth keeps a POST that hit the password wall and replays it after the password, whenever the
owner later opens the same page and types the password. Two rules refuse such a POST (nothing is
written):

1. the form carries a signed issue time (a float) and is refused when it is older than `MAX_AGE`;
2. it is refused when it was issued BEFORE the latest authentication record of the session. A real
   POST follows its page's GET, which was already behind the password; a replay always follows a
   newer password."""

import time

from allauth.account.authentication import get_authentication_records
from django.core import signing
from django.http import HttpRequest
from django.utils.translation import gettext_lazy

MAX_AGE = 15 * 60
TOO_OLD = gettext_lazy("This form is too old. Reopen the page and try again.")


def _salt(scope: str) -> str:
    return f"portal.formage.{scope}"


def issue(scope: str, value: str) -> str:
    """A token that says "`value` was shown now" (kept in a hidden `issued` field)."""
    return signing.dumps({"v": value, "t": time.time()}, salt=_salt(scope), compress=True)


def last_authentication(request: HttpRequest) -> float:
    """The newest authentication record of this session for the signed-in user (0.0: none)."""
    records = get_authentication_records(request, request.user)
    times = [
        r["at"] for r in records if isinstance(r, dict) and isinstance(r.get("at"), int | float)
    ]
    return float(max(times, default=0.0))


def issued_after_login(request: HttpRequest, issued_at: float) -> bool:
    """False when the form was issued before the session's latest authentication record."""
    return issued_at >= last_authentication(request)


def is_fresh(scope: str, token: str, value: str, request: HttpRequest) -> bool:
    """True when `token` was issued for `value` in this scope at most `MAX_AGE` seconds ago and not
    before the latest authentication record of the session."""
    try:
        data = signing.loads(token or "", salt=_salt(scope), max_age=MAX_AGE)
    except signing.BadSignature:
        return False
    if not isinstance(data, dict) or data.get("v") != value:
        return False
    issued_at = data.get("t")
    return isinstance(issued_at, int | float) and issued_after_login(request, float(issued_at))
