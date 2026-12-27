"""Home & banners and Pages routes (plan-009), spliced into portal.urls above the slug catch-all."""

from django.urls import URLPattern, URLResolver, path

from . import views_banner_actions as actions
from . import (
    views_banner_preview,
    views_banners,
    views_page_images,
    views_page_preview,
    views_pages,
)
from . import views_page_actions as page_actions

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
    path("pages/", views_pages.page_list, name="pages"),
    path("pages/new/", views_pages.page_new, name="page_new"),
    path("pages/preview/", views_page_preview.page_preview, name="page_preview"),
    path("pages/images/", views_page_images.page_image_upload, name="page_image_upload"),
    path("pages/<int:page_id>/", views_pages.page_edit, name="page_edit"),
    path("pages/<int:page_id>/starter/", views_pages.page_starter, name="page_starter"),
    path("pages/<int:page_id>/publish/", page_actions.page_publish, name="page_publish"),
    path("pages/<int:page_id>/history/", page_actions.page_history, name="page_history"),
    path(
        "pages/<int:page_id>/versions/<int:number>/",
        page_actions.page_version,
        name="page_version",
    ),
    path(
        "pages/<int:page_id>/versions/<int:number>/restore/",
        page_actions.page_version_restore,
        name="page_version_restore",
    ),
    path(
        "pages/<int:page_id>/versions/<int:number>/withdraw/",
        page_actions.page_version_withdraw,
        name="page_version_withdraw",
    ),
    path("pages/<int:page_id>/delete/", page_actions.page_delete, name="page_delete"),
]
