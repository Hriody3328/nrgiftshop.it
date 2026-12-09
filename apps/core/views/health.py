import logging

from django.db import connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .. import selectors

logger = logging.getLogger(__name__)


def _db_ok() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        logger.warning("healthz: database check failed")
        return False
    return True


@require_GET
@never_cache
def healthz_live(request: HttpRequest) -> JsonResponse:
    """Liveness for the Docker healthcheck: DB answers. Ignores task freshness (no deadlock)."""
    ok = _db_ok()
    return JsonResponse({"status": "ok" if ok else "fail"}, status=200 if ok else 503)


@require_GET
@never_cache
def healthz(request: HttpRequest) -> JsonResponse:
    """For the outside uptime monitor: DB up and no stale task. Task names only go to the log."""
    healthy = False
    if _db_ok():
        stale = selectors.stale_tasks()
        if stale:
            logger.warning("healthz: stale tasks: %s", ", ".join(stale))
        healthy = not stale
    return JsonResponse({"status": "ok" if healthy else "fail"}, status=200 if healthy else 503)
