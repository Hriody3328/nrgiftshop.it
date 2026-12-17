from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from apps.accounts.models import Role
from apps.accounts.permissions import RoleRequiredMixin, require_role
from apps.orders import portal_selectors

from . import menu, services
from .orders import present

PORTAL_ROLES = (Role.OWNER, Role.STAFF)
LATEST_ORDERS = 5


class PortalHomeView(RoleRequiredMixin, TemplateView):
    """Home (plan-008 F01): whole-card links that open the matching filtered list. The owner's
    extra cards (needs review, profit, rate jumps) are built in the owner branch only."""

    allowed_roles = PORTAL_ROLES
    template_name = "portal/home.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        owner = self.request.user.role == Role.OWNER  # type: ignore[union-attr]
        today = timezone.localdate()
        counts = portal_selectors.home_counts(day=today, owner=owner)
        latest = portal_selectors.order_list(tab="all")[:LATEST_ORDERS]
        context: dict[str, object] = {
            **super().get_context_data(**kwargs),
            "today": today,
            "counts": counts,
            "latest": [present.list_row(o) for o in latest],
            "is_owner": owner,
            "all_zero": not any(
                (
                    counts.to_confirm,
                    counts.to_prepare,
                    counts.to_collect_count,
                    counts.deliveries,
                    counts.cancel_requests,
                    counts.low_stock,
                    counts.sales_count,
                )
            ),
            "profit": None,
        }
        if owner:
            from apps.orders import owner_selectors  # owner branch only (S02)

            start, end = present.day_bounds(today)
            context["profit"] = owner_selectors.profit_between(start, end)
        return context

    def render_to_response(self, context: dict[str, object], **kwargs: object) -> HttpResponse:
        response = super().render_to_response(context, **kwargs)
        patch_cache_control(response, no_store=True, private=True)  # it lists customer names
        return response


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
