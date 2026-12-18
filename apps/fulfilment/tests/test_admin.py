"""The read-only shipment admin must not break on a private label file."""

import pytest
from django.urls import reverse

from apps.fulfilment.services import labels

pytestmark = pytest.mark.django_db


def test_the_shipment_admin_shows_the_label_file_name_as_text(
    client, django_user_model, staff, sendcloud_order
):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    labels.label_pdf(shipment.pk)
    shipment.refresh_from_db()
    assert shipment.label_file
    admin_user = django_user_model.objects.create_superuser(
        email="root@example.test", password="pw-123456-xyz"
    )
    client.force_login(admin_user)
    response = client.get(reverse("admin:fulfilment_shipment_change", args=[shipment.pk]))
    assert response.status_code == 200
    assert shipment.label_file.name in response.content.decode()
    assert client.get(reverse("admin:fulfilment_shipment_changelist")).status_code == 200
