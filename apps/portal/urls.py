from django.urls import URLPattern, URLResolver, path

from . import views
from .catalogue.urls import urlpatterns as catalogue_urlpatterns

app_name = "portal"

urlpatterns: list[URLPattern | URLResolver] = [
    path("", views.PortalHomeView.as_view(), name="home"),
    path("language/", views.set_language, name="set_language"),
    *catalogue_urlpatterns,
    # Keep last: one empty page per menu item (slug is looked up in menu.py, unknown -> 404).
    path("<slug:slug>/", views.PortalSectionView.as_view(), name="section"),
]
