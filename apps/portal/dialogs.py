"""Pages that also open in the portal's dialog (templates/portal/partials/_dialog.html)."""

import json

from django.http import HttpRequest, HttpResponse


def in_modal(request: HttpRequest) -> bool:
    """The page opens a form or a list in its dialog (`?modal=1` on an htmx request); a direct
    visit or a boosted link still gets the full page."""
    return request.headers.get("HX-Request") == "true" and request.GET.get("modal") == "1"


def go_to(url: str) -> HttpResponse:
    """Leave the dialog: the portal moves to `url` without a reload (flash messages show there)."""
    response = HttpResponse(status=204)
    response["HX-Location"] = json.dumps({"path": url, "target": "body"})
    return response
