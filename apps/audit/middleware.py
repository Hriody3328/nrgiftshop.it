from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from .context import AuditContext, client_ip_hash, reset_context, set_context


class AuditContextMiddleware:
    """Keeps actor id + salted IP hash in a contextvar for `log_activity()`."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        def actor_id() -> int | None:
            user = getattr(request, "user", None)
            if user is not None and user.is_authenticated:
                return int(user.pk)
            return None

        token = set_context(AuditContext(ip_hash=client_ip_hash(request), actor_id=actor_id))
        try:
            return self.get_response(request)
        finally:
            reset_context(token)
