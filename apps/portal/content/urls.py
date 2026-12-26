"""Home & banners routes (plan-009 slice A), spliced into portal.urls above the slug catch-all."""

from django.urls import URLPattern, URLResolver, path

from . import views_banner_actions as actions
from . import views_banner_preview, views_banners

urlpatterns: list[URLPattern | URLResolver] = [
    path("banners/", views_banners.banner_list_page, name="banners"),
    path("banners/new/", views_banners.banner_new, name="banner_new"),
    path("banners/preview/", views_banner_preview.banner_preview, name="banner_preview"),
    path("banners/<int:banner_id>/", views_banners.banner_edit, name="banner_edit"),
    path("banners/<int:banner_id>/publish/", actions.banner_publish, name="banner_publish"),
    path("banners/<int:banner_id>/end/", actions.banner_end, name="banner_end"),
    path("banners/<int:banner_id>/unpublish/", actions.banner_unpublish, name="banner_unpublish"),
    path("banners/<int:banner_id>/delete/", actions.banner_delete, name="banner_delete"),
    path("banners/<int:banner_id>/duplicate/", actions.banner_duplicate, name="banner_duplicate"),
]
