"""Activity log route (plan-008 F20), spliced into portal.urls above the slug catch-all."""

from django.urls import URLPattern, URLResolver, path

from . import views

urlpatterns: list[URLPattern | URLResolver] = [
    path("activity-log/", views.activity_list, name="activity_log"),
]
