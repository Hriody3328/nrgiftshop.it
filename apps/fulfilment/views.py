"""The Sendcloud webhook endpoint (JSON only, outside i18n_patterns). The signature is checked
over the raw body before anything is stored. Only failed signatures count against the per-IP
limit: a burst of valid events from Sendcloud is never refused."""

import logging
from typing import Any

from allauth.core.internal.httpkit import get_client_ip
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.audit.context import ip_key as make_ip_key
from apps.core import ratelimit
from integrations.sendcloud import is_configured
from integrations.sendcloud.signature import SIGNATURE_HEADER

from .services import webhooks

logger = logging.getLogger("apps.fulfilment")

MAX_BODY_BYTES = 64 * 1024
BAD_SIGNATURE_LIMIT = 10  # failed signatures per IP per window
BAD_SIGNATURE_WINDOW = 600  # seconds


def _json(data: dict[str, Any], status: int = 200) -> JsonResponse:
    response = JsonResponse(data, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _bad_signature(request: HttpRequest) -> HttpResponse:
    verdict = ratelimit.hit(
        "ful:hook:badsig",
        make_ip_key(get_client_ip(request)),
        limit=BAD_SIGNATURE_LIMIT,
        window_seconds=BAD_SIGNATURE_WINDOW,
    )
    if not verdict.allowed:
        response = _json({"code": "rate_limited"}, 429)
        response["Retry-After"] = str(max(verdict.retry_after, 1))
        return response
    return _json({"code": "bad_signature"}, 401)


@csrf_exempt
@require_POST
def sendcloud_webhook(request: HttpRequest) -> HttpResponse:
    """POST /fulfilment/sendcloud/webhook/ -> 200 {"ok": true}; 400 bad body; 401 bad signature;
    404 Sendcloud not configured; 413 over 64 KB; 429 repeated bad signatures; 500 database error
    (Sendcloud retries)."""
    if not is_configured():
        response = HttpResponse(status=404)
        response["Cache-Control"] = "no-store"
        return response
    try:
        declared = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_BODY_BYTES:
        return _json({"code": "too_large"}, 413)
    raw = request.read(MAX_BODY_BYTES + 1)
    if len(raw) > MAX_BODY_BYTES:
        return _json({"code": "too_large"}, 413)
    try:
        webhooks.receive(raw, request.headers.get(SIGNATURE_HEADER, ""))
    except webhooks.BadSignature:
        return _bad_signature(request)
    except webhooks.BadWebhook:
        return _json({"code": "bad_request"}, 400)
    except DatabaseError:
        logger.exception("sendcloud webhook could not be stored")
        return _json({"code": "server_error"}, 500)
    return _json({"ok": True})
