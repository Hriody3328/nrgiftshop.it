import mimetypes
import posixpath

from django.core.exceptions import SuspiciousFileOperation
from django.core.files.storage import storages
from django.http import FileResponse, Http404, HttpRequest, HttpResponse

# Only these are shown inline; everything else is a download (never HTML / SVG inline).
_INLINE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp", "application/pdf"}


def _may_view(request: HttpRequest, path: str) -> bool:
    """Plan-001: owner and staff see every private file. Later plans add per-file rules."""
    user = request.user
    return bool(
        user.is_authenticated
        and user.is_active
        and getattr(user, "role", "")
        in (
            "owner",
            "staff",
        )
    )


# Served only by the portal label route, which applies the retention rule (plan-008 F21).
_RESTRICTED_PREFIXES = ("fulfilment/labels/",)


def private_media(request: HttpRequest, path: str) -> HttpResponse:
    if not _may_view(request, path):
        raise Http404
    if posixpath.normpath(path.replace("\\", "/")).lstrip("/").startswith(_RESTRICTED_PREFIXES):
        raise Http404
    storage = storages["private"]
    try:
        if not storage.exists(path):
            raise Http404
        handle = storage.open(path, "rb")
    except (SuspiciousFileOperation, OSError, ValueError):
        raise Http404 from None
    content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
    inline = content_type in _INLINE_TYPES
    if not inline:
        content_type = "application/octet-stream"
    response = FileResponse(handle, content_type=content_type, as_attachment=not inline)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
