from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from apps.accounts.models import Role
from apps.accounts.permissions import RoleRequiredMixin, require_role

from . import menu, services

PORTAL_ROLES = (Role.OWNER, Role.STAFF)


class PortalHomeView(RoleRequiredMixin, TemplateView):
    allowed_roles = PORTAL_ROLES
    template_name = "portal/home.html"


class PortalSectionView(RoleRequiredMixin, TemplateView):
    """Empty 'coming soon' page for a menu item. Role is checked per item."""

    allowed_roles = PORTAL_ROLES
    template_name = "portal/empty.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        item = menu.find_item(str(self.kwargs["slug"]))
        if item is None:
            raise Http404
        if not item.visible_to(self.request.user.role):  # type: ignore[union-attr]
            raise PermissionDenied
        return {**super().get_context_data(**kwargs), "item": item}


@require_POST
@require_role(*PORTAL_ROLES)
def set_language(request: HttpRequest) -> HttpResponse:
    """Top-bar IT / EN switch: updates `User.language`, then returns to the same page."""
    try:
        services.set_user_language(request.user, request.POST.get("language", ""))  # type: ignore[arg-type]
    except services.InvalidLanguageError:
        return HttpResponse(status=400)
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        target = "/portal/"
    return HttpResponseRedirect(target)
