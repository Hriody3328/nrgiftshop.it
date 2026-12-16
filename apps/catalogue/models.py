"""Catalogue data and DB constraints only. Rules live in services/ (writes) and selectors."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

SKU_REGEX = r"^[A-Z0-9][A-Z0-9-]{2,31}$"


def term_image_path(instance: models.Model, filename: str) -> str:
    return f"catalogue/terms/{uuid.uuid4().hex}.webp"


def product_image_path(instance: "ProductImage", filename: str) -> str:
    return f"catalogue/products/{instance.product_id}/{uuid.uuid4().hex}.webp"


def product_thumb_path(instance: "ProductImage", filename: str) -> str:
    return f"catalogue/products/{instance.product_id}/{uuid.uuid4().hex}_card.webp"


def _not_blank(field: str, name: str) -> models.CheckConstraint:
    return models.CheckConstraint(condition=Q(**{f"{field}__regex": r"\S"}), name=name)


class Category(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name_it = models.CharField(max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    image = models.ImageField(upload_to=term_image_path, null=True, blank=True)
    sort = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort", "id"]
        verbose_name_plural = "categories"
        indexes = [models.Index(fields=["active", "sort"], name="cat_category_active_sort")]
        constraints = [_not_blank("name_it", "cat_category_name_it_not_blank")]

    def __str__(self) -> str:
        return self.name_it


class Occasion(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name_it = models.CharField(max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    image = models.ImageField(upload_to=term_image_path, null=True, blank=True)
    sort = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort", "id"]
        constraints = [_not_blank("name_it", "cat_occasion_name_it_not_blank")]

    def __str__(self) -> str:
        return self.name_it


class Recipient(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name_it = models.CharField(max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    sort = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort", "id"]
        constraints = [_not_blank("name_it", "cat_recipient_name_it_not_blank")]

    def __str__(self) -> str:
        return self.name_it


class Product(models.Model):
    slug_it = models.SlugField(max_length=160, unique=True)
    slug_en = models.SlugField(max_length=160, unique=True)
    name_it = models.CharField(max_length=160)
    name_en = models.CharField(max_length=160, blank=True)
    short_it = models.CharField(max_length=300, blank=True)
    short_en = models.CharField(max_length=300, blank=True)
    description_it = models.TextField(blank=True)
    description_en = models.TextField(blank=True)
    contents_it = models.TextField(blank=True, help_text="One item per line.")
    contents_en = models.TextField(blank=True, help_text="One item per line.")
    origin_it = models.CharField(max_length=120, blank=True)
    origin_en = models.CharField(max_length=120, blank=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    occasions = models.ManyToManyField(Occasion, blank=True, related_name="products")
    recipients = models.ManyToManyField(Recipient, blank=True, related_name="products")
    is_new = models.BooleanField(default=False)
    is_bestseller_pin = models.BooleanField(default=False)
    returnable = models.BooleanField(default=True)
    active = models.BooleanField(default=False)
    is_demo = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    # Cache written by plan-013 (reviews).
    rating_avg = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    rating_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["name_it", "id"]
        indexes = [
            models.Index(fields=["active", "category"], name="cat_product_active_category"),
            models.Index(fields=["created_at"], name="cat_product_created"),
        ]
        constraints = [
            _not_blank("name_it", "cat_product_name_it_not_blank"),
            models.CheckConstraint(
                condition=Q(rating_avg__gte=0) & Q(rating_avg__lte=5),
                name="cat_product_rating_avg_0_5",
            ),
        ]

    def __str__(self) -> str:
        return self.name_it


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to=product_image_path, max_length=200)
    thumb = models.ImageField(upload_to=product_thumb_path, max_length=200)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    alt_it = models.CharField(max_length=200, blank=True)
    alt_en = models.CharField(max_length=200, blank=True)
    sort = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort", "id"]
        indexes = [models.Index(fields=["product", "sort"], name="cat_image_product_sort")]

    def __str__(self) -> str:
        return f"image {self.pk} of product {self.product_id}"


class ProductOption(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="options")
    position = models.PositiveSmallIntegerField()
    name_it = models.CharField(max_length=60)
    name_en = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.CheckConstraint(
                condition=Q(position__in=(1, 2)), name="cat_option_position_1_2"
            ),
            _not_blank("name_it", "cat_option_name_it_not_blank"),
            models.UniqueConstraint(
                fields=["product", "position"], name="cat_option_unique_product_position"
            ),
        ]

    def __str__(self) -> str:
        return self.name_it


class OptionValue(models.Model):
    option = models.ForeignKey(ProductOption, on_delete=models.CASCADE, related_name="values")
    value_it = models.CharField(max_length=60)
    value_en = models.CharField(max_length=60, blank=True)
    sort = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort", "id"]
        constraints = [
            _not_blank("value_it", "cat_optvalue_value_it_not_blank"),
            models.UniqueConstraint(
                fields=["option", "value_it"], name="cat_optvalue_unique_option_value"
            ),
        ]

    def __str__(self) -> str:
        return self.value_it


class Variant(models.Model):
    """What is actually sold. Every product has at least one (D0007)."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    sku = models.CharField(max_length=32, unique=True)
    # RESTRICT: a value in use cannot be deleted; deleting the whole product still cascades.
    value1 = models.ForeignKey(
        OptionValue, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    value2 = models.ForeignKey(
        OptionValue, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    # Price is null until the owner sets it (staff cannot).
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    compare_at_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    weight_g = models.PositiveIntegerField(default=0)
    image = models.ForeignKey(
        ProductImage, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    low_stock_threshold = models.PositiveIntegerField(default=3)
    is_default = models.BooleanField(default=False)
    active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["product", "active"], name="cat_variant_product_active")]
        constraints = [
            models.CheckConstraint(
                condition=Q(sku__regex=SKU_REGEX), name="cat_variant_sku_format"
            ),
            models.CheckConstraint(
                condition=Q(price__isnull=True) | Q(price__gt=0), name="cat_variant_price_gt_0"
            ),
            models.CheckConstraint(
                condition=Q(compare_at_price__isnull=True)
                | (Q(price__isnull=False) & Q(compare_at_price__gt=F("price"))),
                name="cat_variant_compare_gt_price",
            ),
            models.CheckConstraint(
                condition=Q(active=False) | Q(price__isnull=False),
                name="cat_variant_active_needs_price",
            ),
            models.CheckConstraint(
                condition=Q(value2__isnull=True) | Q(value1__isnull=False),
                name="cat_variant_value2_needs_value1",
            ),
            models.UniqueConstraint(
                fields=["product", "value1", "value2"],
                name="cat_variant_unique_combination",
                nulls_distinct=False,
            ),
            models.UniqueConstraint(
                fields=["product"],
                condition=Q(is_default=True),
                name="cat_variant_one_default_per_product",
            ),
        ]

    def __str__(self) -> str:
        return self.sku


class WishlistItem(models.Model):
    """A product a logged-in customer hearted (F16). Lives here: accounts sits below catalogue."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wishlist_items"
    )
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="+")
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "product"], name="cat_wish_unique"),
        ]
        indexes = [models.Index(fields=["user", "-added_at"], name="cat_wish_user_added_idx")]

    def __str__(self) -> str:
        return f"{self.user_id}:{self.product_id}"
