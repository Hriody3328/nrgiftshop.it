from django.contrib import admin
from django.http import HttpRequest

from .models import Shipment


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    """Read-only: shipments change only through the fulfilment services."""

    list_display = ("order", "source", "status", "carrier_code", "tracking_number", "created_at")
    list_filter = ("source", "status", "carrier_code")
    list_select_related = ("order",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False
