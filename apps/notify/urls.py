from django.urls import URLPattern, URLResolver, path

from . import views

app_name = "notify"

urlpatterns: list[URLPattern | URLResolver] = [
    path("", views.status, name="status"),
    path("link/", views.link, name="link"),
    path("unlink/", views.unlink, name="unlink"),
]
