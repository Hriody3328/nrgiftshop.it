"""Fix round 1 / A1: the wishlist views map the service's NotCustomer error to 403."""

import json

import pytest
from django.urls import reverse

from apps.catalogue.services import wishlist as service

pytestmark = pytest.mark.django_db

JSON = "application/json"


def test_not_customer_error_maps_to_403(client, make_user, settings, monkeypatch):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True
    from apps.core import ratelimit

    monkeypatch.setattr(
        ratelimit, "check_all", lambda scopes: type("V", (), {"allowed": True, "retry_after": 0})()
    )

    def _refuse(*args, **kwargs):
        raise service.NotCustomer("erased")

    monkeypatch.setattr(service, "add", _refuse)
    monkeypatch.setattr(service, "merge", _refuse)
    client.force_login(make_user("w@example.test", "customer"))
    item = client.post(
        reverse("storefront:wishlist_items"),
        data=json.dumps({"product_id": 1, "on": True}),
        content_type=JSON,
    )
    assert item.status_code == 403 and item.json()["code"] == "not_customer"
    sync = client.post(
        reverse("storefront:wishlist_sync"), data=json.dumps({"ids": [1]}), content_type=JSON
    )
    assert sync.status_code == 403 and sync.json()["code"] == "not_customer"
