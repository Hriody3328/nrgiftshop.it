"""Load a copy into the fresh database, all or nothing (plan-015 C5, Review 1 B1)."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.core import serializers
from django.core.files import File
from django.core.files.storage import default_storage
from django.core.management.color import no_style
from django.db import connection, models, transaction

from apps.accounts.models import Role, User
from apps.catalogue.models import Category, Occasion, Product, Recipient, Variant
from apps.content.banner_models import Banner
from apps.content.page_models import Page, PageImage, PageKind, PageVersion
from apps.orders.models import Order, Payment
from apps.shop.models import CapZone, ShippingMethod, ShopSettings
from apps.stock.catalogue_hooks import on_variant_created
from apps.stock.checks import run_checks
from apps.stock.models import Purchase, StockMovement, Supplier, VariantStock

from . import spec

# Any row here means this is not the fresh database.
_MUST_BE_EMPTY: tuple[type[models.Model], ...] = (
    Category, Occasion, Recipient, Product, Banner, PageImage, PageVersion, Supplier, Purchase,
    StockMovement, Order, Payment,
)  # fmt: skip

# What the migrations write (shop 0002): any other fee was typed by somebody.
_SEEDED_FEES = {"standard": Decimal("5.90"), "express": Decimal("9.90"), "pickup": Decimal("0.00")}


class _DryRun(Exception):
    """Rolls a finished trial back."""


@dataclass(frozen=True)
class ImportResult:
    counts: dict[str, int]
    files: int
    dry_run: bool


def _read(folder: Path) -> dict[str, Any]:
    try:
        data = json.loads((folder / spec.DATA_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise spec.CopyError(f"{folder / spec.DATA_FILE} cannot be read.") from exc
    if not isinstance(data, dict) or data.get("format") != spec.FORMAT:
        raise spec.CopyError("This folder is not a release copy.")
    allowed = {spec.label(model) for model in spec.MODELS}
    found = Counter(record["model"] for record in data["rows"])
    if set(found) - allowed:
        raise spec.CopyError(f"The copy holds other tables: {sorted(set(found) - allowed)}")
    if dict(found) != data["counts"]:
        raise spec.CopyError("The copy is damaged: the row counts differ.")
    return data


def _check_target(data: dict[str, Any]) -> None:
    here, there = set(spec.schema()), set(data["schema"])
    if here != there:
        raise spec.CopyError(
            "The two databases are not at the same migrations; "
            f"only here: {sorted(here - there)}, only in the copy: {sorted(there - here)}"
        )
    filled = [spec.label(model) for model in _MUST_BE_EMPTY if model._base_manager.exists()]
    if User.objects.filter(role=Role.CUSTOMER).exists():
        filled.append("customers")
    if Page.objects.filter(kind=PageKind.CUSTOM).exists():
        filled.append("custom pages")
    if filled:
        raise spec.CopyError(f"This database is not fresh, it has rows in: {', '.join(filled)}")


def typed_here() -> list[str]:
    """What somebody has already entered on this server and the copy would replace."""
    found = []
    settings_row, seeded = ShopSettings.objects.get(pk=1), ShopSettings()
    for f in ShopSettings._meta.concrete_fields:
        if isinstance(f, models.DateTimeField | models.ForeignKey):
            continue
        if str(getattr(settings_row, f.attname) or "") != str(getattr(seeded, f.attname) or ""):
            found.append(f"shop settings: {f.name}")
    for method in ShippingMethod.objects.order_by("pk"):
        if method.fee != _SEEDED_FEES.get(method.code) or method.cost_to_shop:
            found.append(f"shipping: {method.code}")
    if CapZone.objects.exists():
        found.append("postcode lists")
    drafts = Page.objects.filter(kind=PageKind.SYSTEM).exclude(draft_digest="")
    return found + [f"page draft: {key}" for key in drafts.values_list("key", flat=True)]


def _check_typed(*, replace: bool) -> None:
    typed = typed_here()
    if typed and not replace:
        raise spec.CopyError(
            "The copy would replace what was entered on this server: "
            + ", ".join(typed)
            + ". Run it with --replace-settings only if that may be lost."
        )


def _media_file(folder: Path, name: str) -> Path:
    root = (folder / spec.MEDIA_DIR).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise spec.CopyError(f"The picture {name} is not in the copy.")
    return path


def _check_files(folder: Path, files: dict[str, str]) -> None:
    for name, expected in files.items():
        if not name.lower().endswith(spec.PICTURE_SUFFIXES):
            raise spec.CopyError(f"{name} is not a picture.")
        with _media_file(folder, name).open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise spec.CopyError(f"The picture {name} is damaged.")
        if default_storage.exists(name):
            raise spec.CopyError(f"The picture {name} is already on this server.")


@contextmanager
def _stored(folder: Path, files: dict[str, str], *, keep: bool) -> Iterator[None]:
    """The pictures are in place during the block, and taken away again when it fails."""
    done: list[str] = []
    ok = False
    try:
        for name in files:
            done.append(name)  # first: a write that stops halfway leaves a file too
            with _media_file(folder, name).open("rb") as source:
                saved = default_storage.save(name, File(source))
            if saved != name:
                done.append(saved)
            if saved != name:
                raise spec.CopyError(f"The picture {name} could not keep its name.")
        yield
        ok = keep
    finally:
        if not ok:
            for name in done:
                default_storage.delete(name)


def _values(row: models.Model, *, without: tuple[str, ...]) -> dict[str, Any]:
    return {
        f.attname: getattr(row, f.attname)
        for f in row._meta.concrete_fields
        if not f.primary_key and f.attname not in without
    }


def _merge(row: models.Model) -> None:
    """A row whose twin the migrations have made here. `update()` keeps the target's own key."""
    if isinstance(row, ShopSettings):
        changed = ShopSettings.objects.filter(pk=1).update(**_values(row, without=()))
    elif isinstance(row, ShippingMethod):
        target = ShippingMethod.objects.filter(code=row.code)
        changed = target.update(**_values(row, without=("code",)))
    elif isinstance(row, Page) and row.kind == PageKind.SYSTEM:
        target_page = Page.objects.filter(kind=PageKind.SYSTEM, key=row.key)
        changed = target_page.update(**_values(row, without=("kind", "key")))
    else:  # a custom page: nothing points at its key, and the seeded pages may already have it
        row.pk = None
        row.save(force_insert=True)
        return
    if changed != 1:
        raise spec.CopyError(f"{spec.label(type(row))} {row} is not on this server.")


def _load(records: list[dict[str, Any]]) -> None:
    order = {spec.label(model): i for i, model in enumerate(spec.MODELS)}
    ordered = sorted(records, key=lambda r: (order[r["model"]], r["pk"]))
    CapZone.objects.all().delete()  # the copy brings the whole list
    for item in serializers.deserialize("python", ordered):
        spec.neutral(item.object)
        if isinstance(item.object, CapZone) or not isinstance(item.object, spec.MERGED):
            item.save(force_insert=True)  # raw: the stored dates stay as they are
        else:
            _merge(item.object)
    for variant in Variant.objects.order_by("pk"):
        on_variant_created(variant)
    with connection.cursor() as cursor:
        for sql in connection.ops.sequence_reset_sql(no_style(), list(spec.MODELS)):
            cursor.execute(sql)


def _problems(data: dict[str, Any]) -> list[str]:
    """The no-go checks of plan-015 §4, run before the commit."""
    found = []
    for model in spec.MODELS:
        expected = data["counts"].get(spec.label(model), 0)
        count = model._base_manager.count()
        if count != expected:
            found.append(f"{spec.label(model)}: {count} rows, {expected} in the copy")
    if VariantStock.objects.count() != Variant.objects.count():
        found.append("a variant has no stock row")
    if VariantStock.objects.exclude(on_hand=0, reserved=0, damaged=0).exists():
        found.append("a variant has stock")
    images = set(PageImage.objects.values_list("pk", flat=True))
    for page in Page.objects.all():
        if set(page.draft_image_ids) - images:
            found.append(f"page {page.key or page.slug} uses a picture that is not here")
    used = {
        name
        for model in spec.MODELS
        for row in model._base_manager.all()
        for name in spec.file_names(row)
    }
    found += [f"{name} is missing" for name in sorted(used) if not default_storage.exists(name)]
    unused = sorted(set(data["files"]) - used)
    if unused:
        found.append(f"no row uses {unused[:5]}")
    connection.check_constraints()
    return found + run_checks()


def import_copy(folder: Path, *, dry_run: bool = False, replace: bool = False) -> ImportResult:
    """Load `folder` into this database. A trial does the same work, then undoes all of it.
    `replace`: also over settings and page drafts that were typed on this server."""
    data = _read(folder)
    _check_target(data)
    _check_typed(replace=replace)
    _check_files(folder, data["files"])
    try:
        with _stored(folder, data["files"], keep=not dry_run), transaction.atomic():
            _check_target(data)
            _check_typed(replace=replace)
            _load(data["rows"])
            problems = _problems(data)
            if problems:
                raise spec.CopyError("Nothing was loaded: " + "; ".join(problems[:20]))
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return ImportResult(data["counts"], len(data["files"]), dry_run)
