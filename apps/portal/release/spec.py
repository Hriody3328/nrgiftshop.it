"""What the copy holds, and the shape of its folder: `data.json` plus `media/<name>`."""

from django.conf import settings
from django.db import connection, models
from django.db.migrations.recorder import MigrationRecorder

from apps.catalogue.models import (
    Category,
    Occasion,
    OptionValue,
    Product,
    ProductImage,
    ProductOption,
    Recipient,
    Variant,
)
from apps.content.banner_models import Banner, BannerStatus
from apps.content.page_models import Page, PageImage
from apps.shop.models import CapZone, ShippingMethod, ShopSettings
from apps.stock.models import Supplier

FORMAT = "nrgiftshop-release-copy/1"
DATA_FILE = "data.json"
MEDIA_DIR = "media"

# Inserted with their own primary keys, parents first: nothing else in the copy has a natural key
# and the page drafts hold image ids in a plain list.
KEPT_KEYS: tuple[type[models.Model], ...] = (
    Category, Occasion, Recipient, Product, ProductImage, ProductOption, OptionValue, Variant,
    PageImage, Banner, Supplier,
)  # fmt: skip
# Rows the migrations create on the server too: updated in place, or added with a new key.
MERGED: tuple[type[models.Model], ...] = (ShopSettings, ShippingMethod, CapZone, Page)
MODELS = (*KEPT_KEYS, *MERGED)

# What the shop's upload code stores. Anything else would be served as a page of our own site.
PICTURE_SUFFIXES = (".webp", ".jpg", ".jpeg", ".png", ".avif")

# The tables whose columns must be the same on both sides.
_APPS = ("catalogue", "content", "shop", "stock")


class CopyError(Exception):
    """The copy cannot go on; the message is for the person at the keyboard."""


def label(model: type[models.Model]) -> str:
    return model._meta.label_lower


def schema() -> list[str]:
    """The applied migrations of the copied apps: both databases must be at the same point."""
    applied = MigrationRecorder(connection).applied_migrations()
    return sorted(f"{app}.{name}" for app, name in applied if app in _APPS)


def file_names(row: models.Model) -> list[str]:
    """The stored files of one row. Only the public storage may be copied."""
    names = []
    for field in row._meta.concrete_fields:
        if isinstance(field, models.FileField):
            name = getattr(row, field.attname).name
            if name:
                if getattr(field.storage, "base_url", None) != settings.MEDIA_URL:
                    raise CopyError(f"{label(type(row))}.{field.name} is not public media.")
                if not str(name).lower().endswith(PICTURE_SUFFIXES):
                    raise CopyError(f"{name} is not a picture.")
                names.append(str(name))
    return names


def user_fields(model: type[models.Model]) -> list[str]:
    """FKs to users: emptied, because no user is copied."""
    return [
        f.attname
        for f in model._meta.concrete_fields
        if isinstance(f, models.ForeignKey) and f.related_model._meta.label == "accounts.User"
    ]


def neutral(row: models.Model) -> None:
    """Nothing is live and nobody is named: done when writing the copy and again when loading it,
    so an edited file cannot publish anything."""
    for attname in user_fields(type(row)):
        setattr(row, attname, None)
    if isinstance(row, Banner):
        row.status = BannerStatus.DRAFT
        row.published_at = None
    elif isinstance(row, Page):  # no version is copied: the owner publishes on the server
        row.published_digest = ""
        row.first_published_at = None
