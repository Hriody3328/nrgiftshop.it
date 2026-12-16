"""Fresh authentication stamp for sensitive customer actions (plan-007 S05).

The stamp is written when the customer proves who they are (login, password re-entry, Google
reauthenticate; see signals.py) and expires after `CUSTOMER_REAUTH_SECONDS`."""

import time

from django.conf import settings
from django.http import HttpRequest

from .models import User

SESSION_KEY = "nr_auth"


def mark(request: HttpRequest, user: User) -> None:
    request.session[SESSION_KEY] = {"uid": user.pk, "at": int(time.time())}


def is_fresh(request: HttpRequest) -> bool:
    """The stamp belongs to the logged-in user and is at most CUSTOMER_REAUTH_SECONDS old."""
    user = request.user
    stamp = request.session.get(SESSION_KEY)
    if not user.is_authenticated or not isinstance(stamp, dict):
        return False
    at = stamp.get("at")
    if stamp.get("uid") != user.pk or not isinstance(at, int):
        return False
    age = time.time() - at
    return 0 <= age <= settings.CUSTOMER_REAUTH_SECONDS
