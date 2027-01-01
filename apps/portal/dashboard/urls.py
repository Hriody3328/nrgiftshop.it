from django.urls import URLPattern, URLResolver, path

from . import views

urlpatterns: list[URLPattern | URLResolver] = [
    path("insights.xlsx", views.insights_xlsx, name="insights_xlsx"),
]
