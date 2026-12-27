"""The image upload of the page editor (plan-009 slice B, AC14). The editor script posts one file
with the CSRF header and reads JSON."""

from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.content.errors import NotOwner, PageInvalid
from apps.content.services.pages import upload_page_image


def _json(data: dict[str, Any], status: int) -> JsonResponse:
    response = JsonResponse(data, status=status)
    response["Cache-Control"] = "no-store"
    return response


@require_role(Role.OWNER)
@require_POST
def page_image_upload(request: HttpRequest) -> JsonResponse:
    """201 `{id, url, width, height}` or 422 `{error}`."""
    file = request.FILES.get("image")
    if file is None:
        return _json({"error": "Choose an image to upload."}, 422)
    try:
        image = upload_page_image(actor=request.user, file=file)
    except PageInvalid as exc:
        return _json({"error": " ".join(exc.errors["image"])}, 422)
    except NotOwner:  # demoted while the request waited
        raise PermissionDenied from None
    return _json(
        {"id": image.pk, "url": image.file.url, "width": image.width, "height": image.height},
        201,
    )
