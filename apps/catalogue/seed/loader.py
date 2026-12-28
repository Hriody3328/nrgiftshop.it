"""Load the demo catalogue (plan-002 F14). Only calls catalogue services, as SYSTEM.

Idempotent: terms match by slug, products by SKU. An existing demo product with missing photos
(an earlier `--images=none` run, or a run that stopped half way) gets them and goes online on
the next run.
"""

import io
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from django.conf import settings
from django.utils import timezone
from django.utils.module_loading import import_string
from PIL import Image

from integrations.imagefetch.protocol import ImageFetcher, ImageFetchError

from ..errors import CatalogueError, ImageRejectedError, LimitError
from ..models import Category, Occasion, Product, ProductImage, Recipient, Variant
from ..services import images, products, taxonomy
from ..services._common import SYSTEM
from ..services.prices import FROM_SYSTEM

ImageMode = Literal["download", "placeholder", "none"]
DATA_FILE = Path(__file__).with_name("demo_catalogue.json")
BRAND_COLOUR = (134, 16, 22)  # #861016, the shop's bordeaux
PLACEHOLDER_SIZE = (1200, 1500)


@dataclass
class SeedReport:
    terms_created: int = 0
    products_created: int = 0
    products_existing: int = 0
    products_activated: int = 0
    images_downloaded: int = 0
    images_placeholder: int = 0
    products_refreshed: int = 0
    terms_refreshed: int = 0
    problems: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [
            f"terms created: {self.terms_created}",
            f"products created: {self.products_created} (already there: {self.products_existing})",
            f"products activated: {self.products_activated}",
            f"images: {self.images_downloaded} downloaded, {self.images_placeholder} placeholders",
        ]
        if self.products_refreshed or self.terms_refreshed:
            out.append(
                f"photos replaced: {self.products_refreshed} products, {self.terms_refreshed} terms"
            )
        return out + [f"problem: {p}" for p in self.problems]


def placeholder_image() -> bytes:
    """A solid brand-colour PNG, used offline and when a download fails."""
    out = io.BytesIO()
    Image.new("RGB", PLACEHOLDER_SIZE, BRAND_COLOUR).save(out, format="PNG")
    return out.getvalue()


def default_fetcher() -> ImageFetcher:
    fetcher: ImageFetcher = import_string(settings.IMAGE_FETCH_CLIENT)()
    return fetcher


class _ImageSource:
    """Gives image bytes for a URL: download with per-image placeholder fallback."""

    def __init__(self, mode: ImageMode, fetcher: ImageFetcher | None, report: SeedReport) -> None:
        self.mode, self.report = mode, report
        self.fetcher = fetcher if mode == "download" else None
        self._placeholder: bytes | None = None
        if mode == "download" and self.fetcher is None:
            self.fetcher = default_fetcher()

    def placeholder(self) -> bytes:
        if self._placeholder is None:
            self._placeholder = placeholder_image()
        return self._placeholder

    def get(self, url: str) -> io.BytesIO:
        if self.fetcher is not None:
            try:
                data = self.fetcher.fetch(url)
                self.report.images_downloaded += 1
                return io.BytesIO(data)
            except ImageFetchError as exc:
                self.report.problems.append(f"download failed ({exc}): {url}")
        self.report.images_placeholder += 1
        return io.BytesIO(self.placeholder())


def load_data() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return data


def _seed_terms(
    kind: str,
    rows: list[dict[str, Any]],
    model: type[Any],
    source: _ImageSource | None,
    report: SeedReport,
) -> dict[str, Any]:
    by_slug: dict[str, Any] = {}
    for row in rows:
        term = model.objects.filter(slug=row["slug"]).first()
        if term is None:
            term = _create_term(kind, row, source, report)
            report.terms_created += 1
        by_slug[row["slug"]] = term
    return by_slug


def _create_term(
    kind: str, row: dict[str, Any], source: _ImageSource | None, report: SeedReport
) -> Any:
    kwargs: dict[str, Any] = {"name_en": row["name_en"], "slug": row["slug"]}
    if source is None or not row.get("image"):
        return taxonomy.save_term(kind, actor=SYSTEM, name_it=row["name_it"], **kwargs)
    try:
        return taxonomy.save_term(
            kind, actor=SYSTEM, name_it=row["name_it"], image=source.get(row["image"]), **kwargs
        )
    except ImageRejectedError:
        report.problems.append(f"image refused, placeholder used: {row['image']}")
        report.images_downloaded = max(report.images_downloaded - 1, 0)
        report.images_placeholder += 1
        return taxonomy.save_term(
            kind,
            actor=SYSTEM,
            name_it=row["name_it"],
            image=io.BytesIO(source.placeholder()),
            **kwargs,
        )


def _add_photos(
    product: Product, row: dict[str, Any], source: _ImageSource, report: SeedReport, skip: int = 0
) -> None:
    """Add the photos of `row` after the first `skip` (those are already there)."""
    for item in row["images"][skip:]:
        file = source.get(item["url"])
        try:
            images.add_product_image(
                product, file, actor=SYSTEM, alt_it=item.get("alt_it", ""), alt_en=""
            )
        except ImageRejectedError:
            # A downloaded file the checks refuse: fall back to the placeholder for this one.
            report.problems.append(f"image refused, placeholder used: {item['url']}")
            report.images_downloaded = max(report.images_downloaded - 1, 0)
            report.images_placeholder += 1
            images.add_product_image(
                product,
                io.BytesIO(source.placeholder()),
                actor=SYSTEM,
                alt_it=item.get("alt_it", ""),
            )


def _go_online(product: Product, report: SeedReport) -> None:
    products.set_product_active(product, True, actor=SYSTEM)
    report.products_activated += 1


def _create_product(
    row: dict[str, Any],
    cats: dict[str, Category],
    occs: dict[str, Occasion],
    recs: dict[str, Recipient],
) -> Product:
    return products.create_product(
        actor=SYSTEM,
        category=cats[row["category"]],
        name_it=row["name_it"],
        occasions=[occs[s] for s in row["occasions"]],
        recipients=[recs[s] for s in row["recipients"]],
        sku=row["sku"],
        price=Decimal(row["price"]),
        compare_at_price=Decimal(row["compare_at_price"]) if row["compare_at_price"] else None,
        weight_g=row["weight_g"],
        price_source=FROM_SYSTEM,
        short_it=row["short_it"],
        description_it=row["description_it"],
        contents_it=row["contents_it"],
        origin_it=row["origin_it"],
        is_new=row["is_new"],
        is_bestseller_pin=row["is_bestseller_pin"],
        returnable=row["returnable"],
        is_demo=True,
        created_at=timezone.now() - timedelta(days=row["age_days"]),
    )


def load(*, images_mode: ImageMode = "download", fetcher: ImageFetcher | None = None) -> SeedReport:
    report = SeedReport()
    data = load_data()
    source = _ImageSource(images_mode, fetcher, report) if images_mode != "none" else None
    cats = _seed_terms("category", data["categories"], Category, source, report)
    occs = _seed_terms("occasion", data["occasions"], Occasion, source, report)
    recs = _seed_terms("recipient", data["recipients"], Recipient, None, report)
    for row in data["products"]:
        variant = Variant.objects.select_related("product").filter(sku=row["sku"]).first()
        if variant is None:
            product = _create_product(row, cats, occs, recs)
            report.products_created += 1
        else:
            product = variant.product
            report.products_existing += 1
        if source is None or not product.is_demo:
            continue
        have = ProductImage.objects.filter(product=product).count()
        if have < len(row["images"]):  # new, photo-less (--images=none) or an interrupted run
            _add_photos(product, row, source, report, skip=have)
            if not product.active and not products.activation_problems(product):
                _go_online(product, report)
    return report


class _Cache:
    """Each URL is downloaded once per run (several demo rows share a photo)."""

    def __init__(self, fetcher: ImageFetcher) -> None:
        self.fetcher = fetcher
        self.blobs: dict[str, bytes] = {}

    def get(self, url: str) -> bytes:
        if url not in self.blobs:
            self.blobs[url] = self.fetcher.fetch(url)
        return self.blobs[url]


def refresh_demo_images(*, fetcher: ImageFetcher | None = None) -> SeedReport:
    """Download the demo photos again and put them in place of the current ones (for example the
    bordeaux placeholders of an offline run). Demo products and the demo categories / occasions
    only: owner-made products are never touched. A product keeps its old photos unless all its
    new photos downloaded and passed the image checks."""
    report = SeedReport()
    data = load_data()
    cache = _Cache(fetcher or default_fetcher())
    for kind, model in (("category", Category), ("occasion", Occasion)):
        for row in data["categories" if kind == "category" else "occasions"]:
            term = model.objects.filter(slug=row["slug"]).first()
            if term is None or not row.get("image"):
                continue
            try:
                blob = cache.get(row["image"])
                taxonomy.save_term(
                    kind,
                    actor=SYSTEM,
                    instance=term,
                    name_it=term.name_it,
                    name_en=term.name_en,
                    image=io.BytesIO(blob),
                )
            except (ImageFetchError, ImageRejectedError) as exc:
                report.problems.append(f"{kind} {row['slug']}: photo kept ({exc})")
                continue
            report.images_downloaded += 1
            report.terms_refreshed += 1
    for row in data["products"]:
        variant = Variant.objects.select_related("product").filter(sku=row["sku"]).first()
        if variant is None or not variant.product.is_demo or not row["images"]:
            continue
        product = variant.product
        try:
            blobs = [cache.get(item["url"]) for item in row["images"]]
        except ImageFetchError as exc:
            report.problems.append(f"{row['sku']}: photos kept, download failed ({exc})")
            continue
        old = list(ProductImage.objects.filter(product=product).order_by("sort", "pk"))
        added: list[ProductImage] = []
        try:
            for blob, item in zip(blobs, row["images"], strict=True):
                added.append(
                    images.add_product_image(
                        product, io.BytesIO(blob), actor=SYSTEM, alt_it=item.get("alt_it", "")
                    )
                )
        except (ImageRejectedError, LimitError) as exc:
            for image in added:  # undo: the product keeps exactly its old photos
                images.delete_image(image, actor=SYSTEM)
            report.problems.append(f"{row['sku']}: photos kept ({exc})")
            continue
        for image in old:
            images.delete_image(image, actor=SYSTEM)
        report.images_downloaded += len(blobs)
        report.products_refreshed += 1
        product.refresh_from_db()
        if not product.active and not products.activation_problems(product):
            _go_online(product, report)
    return report


def remove_demo(*, confirm: Callable[[int], bool] | None = None) -> tuple[int, list[str]]:
    """Delete the demo products only (never owner-made ones). Returns (deleted, problems)."""
    demo = list(Product.objects.filter(is_demo=True))
    if confirm is not None and demo and not confirm(len(demo)):
        return 0, ["cancelled"]
    deleted, problems = 0, []
    for product in demo:
        try:
            products.delete_product(product, actor=SYSTEM)
            deleted += 1
        except CatalogueError as exc:
            problems.append(f"{product.name_it}: {'; '.join(exc.reasons)}")
    return deleted, problems
