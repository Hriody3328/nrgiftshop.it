"""Login hook: the guest cart of the session joins the account cart (connected in
`OrdersConfig.ready()`)."""

from typing import Any

from . import services


def on_user_logged_in(sender: Any, request: Any = None, user: Any = None, **kwargs: Any) -> None:
    if request is None or user is None:
        return
    services.merge_on_login(sender, request, user)
