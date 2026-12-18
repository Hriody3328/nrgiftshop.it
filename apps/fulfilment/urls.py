from django.urls import path

from . import views

app_name = "fulfilment"

urlpatterns = [
    path("sendcloud/webhook/", views.sendcloud_webhook, name="sendcloud_webhook"),
]
