"""One stub view for every Build A portal route that is not built yet (plan-008 section 5, A0).

The real packages replace the route's view; `placeholder` lets `orders.checks` tell a stub
from a real page: `resolve(url).func.placeholder`.
"""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from apps.accounts.permissions import require_role

from . import menu
from .views import PORTAL_ROLES


def _item_for(path: str) -> menu.MenuItem:
    """Menu item named by the first path segment after `/portal/` (for the page title)."""
    segment = path.removeprefix(menu.PORTAL_PREFIX).split("/", 1)[0]
    for item in menu.all_items():
        if item.key == segment:
            return item
    return menu.HOME


@require_role(*PORTAL_ROLES)
def placeholder_view(request: HttpRequest, **kwargs: object) -> HttpResponse:
    """The same 'coming soon' page as the catch-all, for any method."""
    return render(request, "portal/empty.html", {"item": _item_for(request.path)})


# Set after decoration: `resolve()` returns the outermost callable (the decorator's wrapper).
placeholder_view.placeholder = True  # type: ignore[attr-defined]
