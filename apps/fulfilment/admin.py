from django.contrib import admin
from django.http import HttpRequest

from .models import SendcloudWebhookEvent, Shipment


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    """Read-only: shipments change only through the fulfilment services."""

    list_display = ("order", "source", "status", "carrier_code", "tracking_number", "created_at")
    list_filter = ("source", "status", "carrier_code")
    list_select_related = ("order",)
    # The private storage has no URL, so the file field (which renders a link) is replaced by its
    # name as plain text.
    exclude = ("label_file",)
    readonly_fields = ("label_file_name",)

    @admin.display(description="Label file")
    def label_file_name(self, obj: Shipment) -> str:
        return obj.label_file.name if obj.label_file else ""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False


@admin.register(SendcloudWebhookEvent)
class SendcloudWebhookEventAdmin(admin.ModelAdmin):
    """Read-only audit trail of Sendcloud deliveries (the body is not shown)."""

    list_display = ("received_at", "action", "parcel_id", "status_code", "result")
    list_filter = ("result",)
    exclude = ("raw_body",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False
