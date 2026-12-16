from django.contrib import admin
from django.http import HttpRequest

from .models import PaymentAttempt, PayPalCheck, PayPalWebhookEvent, RefundAttempt


class ReadOnlyAdmin(admin.ModelAdmin):
    """Read-only (S9): payment data is changed only by the payments services."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False


@admin.register(PaymentAttempt)
class PaymentAttemptAdmin(ReadOnlyAdmin):
    list_display = ("invoice_id", "order", "purpose", "amount", "status", "created_at")
    list_filter = ("status", "purpose")
    list_select_related = ("order",)


@admin.register(RefundAttempt)
class RefundAttemptAdmin(ReadOnlyAdmin):
    list_display = ("request_id", "order", "amount", "reason", "status", "created_at")
    list_filter = ("status", "reason")
    list_select_related = ("order",)


@admin.register(PayPalWebhookEvent)
class PayPalWebhookEventAdmin(ReadOnlyAdmin):
    list_display = ("event_id", "event_type", "status", "tries", "received_at")
    list_filter = ("status", "event_type")
    exclude = ("raw_body", "headers")  # personal data stays out of the admin


@admin.register(PayPalCheck)
class PayPalCheckAdmin(ReadOnlyAdmin):
    list_display = ("mode", "ok", "checked_at")
