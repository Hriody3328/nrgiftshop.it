from django.contrib import admin
from django.http import HttpRequest

from .models import Category, Occasion, Product, ProductImage, Recipient, Variant


class ReadOnlyAdmin(admin.ModelAdmin):
    """Read-only by default: daily catalogue work happens in the portal."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object | None = None) -> bool:
        return False


@admin.register(Category)
class CategoryAdmin(ReadOnlyAdmin):
    list_display = ("id", "slug", "name_it", "sort", "active")


@admin.register(Occasion)
class OccasionAdmin(ReadOnlyAdmin):
    list_display = ("id", "slug", "name_it", "sort")


@admin.register(Recipient)
class RecipientAdmin(ReadOnlyAdmin):
    list_display = ("id", "slug", "name_it", "sort")


@admin.register(Product)
class ProductAdmin(ReadOnlyAdmin):
    list_display = ("id", "name_it", "category", "active", "is_demo", "updated_at")
    list_filter = ("active", "is_demo", "category")
    search_fields = ("name_it", "name_en", "slug_it")
    list_select_related = ("category",)


@admin.register(ProductImage)
class ProductImageAdmin(ReadOnlyAdmin):
    list_display = ("id", "product", "sort", "width", "height")
    list_select_related = ("product",)


@admin.register(Variant)
class VariantAdmin(ReadOnlyAdmin):
    list_display = ("sku", "product", "price", "is_default", "active")
    list_filter = ("active", "is_default")
    search_fields = ("sku",)
    list_select_related = ("product",)
