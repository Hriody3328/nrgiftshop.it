from django.urls import URLPattern, URLResolver, path

from .views.health import healthz, healthz_live

app_name = "core"

urlpatterns: list[URLPattern | URLResolver] = [
    path("healthz", healthz, name="healthz"),
    path("healthz/live", healthz_live, name="healthz-live"),
]
