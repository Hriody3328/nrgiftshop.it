from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("paypal/attempts/", views.create_attempt, name="create_attempt"),
    path(
        "paypal/attempts/<str:paypal_order_id>/capture/",
        views.capture_attempt,
        name="capture_attempt",
    ),
    path("paypal/webhook/", views.webhook, name="webhook"),
]
