from django.urls import URLPattern, URLResolver, path

from . import views

app_name = "storefront"

urlpatterns: list[URLPattern | URLResolver] = [
    path("", views.HomePlaceholderView.as_view(), name="home"),
]
