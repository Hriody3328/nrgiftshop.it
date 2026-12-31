"""Read the approved rows and their pictures into a folder. Never writes to the database."""

import hashlib
import json
import shutil
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from django.core import serializers
from django.core.files.storage import default_storage
from django.db import models, transaction
from django.utils import timezone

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
from apps.content.banner_models import Banner
from apps.content.page_models import Page, PageImage
from apps.shop.models import CapZone, ShippingMethod, ShopSettings
from apps.stock.models import Supplier

from . import spec


@dataclass(frozen=True)
class ExportResult:
    counts: dict[str, int]
    files: int
    products: list[tuple[int, str]]  # copied
    left_out: list[tuple[int, str]]
    empty_categories: list[str]  # copied, but without a product


def _chosen_products(*, with_demo: bool, skip: Collection[int]) -> models.QuerySet[Product]:
    unknown = set(skip) - set(Product.objects.filter(pk__in=skip).values_list("pk", flat=True))
    if unknown:
        raise spec.CopyError(f"No product with id {sorted(unknown)}.")
    chosen = Product.objects.exclude(pk__in=skip)
    return chosen if with_demo else chosen.filter(is_demo=False)


def _rows(products: list[int], *, with_suppliers: bool) -> Iterable[models.Model]:
    yield from Category.objects.order_by("pk")
    yield from Occasion.objects.order_by("pk")
    yield from Recipient.objects.order_by("pk")
    yield from Product.objects.filter(pk__in=products).order_by("pk")
    yield from ProductImage.objects.filter(product_id__in=products).order_by("pk")
    yield from ProductOption.objects.filter(product_id__in=products).order_by("pk")
    yield from OptionValue.objects.filter(option__product_id__in=products).order_by("pk")
    yield from Variant.objects.filter(product_id__in=products).order_by("pk")
    pages = list(Page.objects.order_by("pk"))
    used = {pk for page in pages for pk in page.draft_image_ids}
    used |= {page.lead_image_id for page in pages if page.lead_image_id}
    yield from PageImage.objects.filter(pk__in=used).order_by("pk")
    yield from Banner.objects.order_by("pk")
    if with_suppliers:
        yield from Supplier.objects.order_by("pk")
    yield from ShopSettings.objects.all()
    yield from ShippingMethod.objects.order_by("pk")
    yield from CapZone.objects.order_by("pk")
    yield from pages


def _named(rows: models.QuerySet[Product]) -> list[tuple[int, str]]:
    return list(rows.order_by("pk").values_list("pk", "name_it"))


def _copy_file(name: str, target: Path) -> str:
    """Copy one public file; returns its SHA-256."""
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with default_storage.open(name, "rb") as source, target.open("wb") as out:
        for chunk in source.chunks():
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest()


def export_copy(
    folder: Path,
    *,
    with_demo: bool = False,
    skip: Collection[int] = (),
    with_suppliers: bool = False,
) -> ExportResult:
    """Write the copy to `folder` (new or empty). Demo products stay out unless asked for."""
    if folder.exists() and any(folder.iterdir()):
        raise spec.CopyError(f"{folder} is not empty.")
    folder.mkdir(parents=True, exist_ok=True)
    try:
        return _export(folder, with_demo=with_demo, skip=skip, with_suppliers=with_suppliers)
    except Exception:
        shutil.rmtree(folder)  # it was empty: a half copy must not be taken for a whole one
        raise


def _export(
    folder: Path, *, with_demo: bool, skip: Collection[int], with_suppliers: bool
) -> ExportResult:
    with transaction.atomic():
        chosen = _chosen_products(with_demo=with_demo, skip=skip)
        copied = _named(chosen)
        left_out = _named(Product.objects.exclude(pk__in=[pk for pk, _name in copied]))
        rows = list(_rows([pk for pk, _name in copied], with_suppliers=with_suppliers))
        for row in rows:
            spec.neutral(row)
        # the many-to-many ids are read here, inside the same transaction
        records = json.loads(serializers.serialize("json", rows))
        schema = spec.schema()
        empty = Category.objects.exclude(products__in=chosen).order_by("pk")
        empty_categories = list(empty.values_list("name_it", flat=True))
    names = sorted({name for row in rows for name in spec.file_names(row)})
    missing = [name for name in names if not default_storage.exists(name)]
    if missing:
        raise spec.CopyError(f"{len(missing)} picture(s) are missing on disk: {missing[:5]}")
    files = {name: _copy_file(name, folder / spec.MEDIA_DIR / name) for name in names}
    counts = Counter(record["model"] for record in records)
    data = {
        "format": spec.FORMAT,
        "made_at": timezone.now().isoformat(),
        "schema": schema,
        "counts": dict(counts),
        "files": files,
        "rows": records,
    }
    text = json.dumps(data, ensure_ascii=False, indent=1)
    (folder / spec.DATA_FILE).write_text(text, encoding="utf-8", newline="\n")
    return ExportResult(dict(counts), len(files), copied, left_out, empty_categories)
