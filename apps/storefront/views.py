from django.views.generic import TemplateView


class HomePlaceholderView(TemplateView):
    """Placeholder home that shows the base layout. Real pages arrive with plan-003."""

    template_name = "storefront/home_placeholder.html"
