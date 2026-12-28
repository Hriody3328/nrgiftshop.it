import io
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from PIL import Image

from apps.audit.models import ActivityLog
from apps.catalogue.models import (
    Category,
    Occasion,
    Product,
    ProductImage,
    Recipient,
    Variant,
)
from apps.catalogue.seed import loader
from apps.catalogue.services import products
from apps.catalogue.services._common import SYSTEM
from integrations.imagefetch.fake import FakeImageFetcher

pytestmark = pytest.mark.django_db


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (80, 100), (10, 120, 60)).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def small_data(monkeypatch):
    """Three real demo rows (one with a compare-at price, one box) keep these tests fast."""
    full = loader.load_data()
    wanted = {"DEMO-004", "DEMO-048", "DEMO-001"}
    small = {**full, "products": [p for p in full["products"] if p["sku"] in wanted]}
    monkeypatch.setattr(loader, "load_data", lambda: small)
    return small


def test_json_matches_the_demo_counts():
    data = loader.load_data()
    rows = data["products"]
    per_cat: dict[str, int] = {}
    for p in rows:
        per_cat[p["category"]] = per_cat.get(p["category"], 0) + 1
    assert per_cat == {
        "fiori": 5,
        "pasticceria": 10,
        "gastronomia": 8,
        "casa": 7,
        "bellezza": 4,
        "gioielli": 6,
        "pelletteria": 3,
        "cartoleria": 3,
        "box-regalo": 6,
    }
    assert len(rows) == 52
    skus = [p["sku"] for p in rows]
    assert skus == [f"DEMO-{i:03d}" for i in range(1, 54) if i != 43]
    assert sum(1 for p in rows if p["compare_at_price"]) == 3
    assert sum(p["is_bestseller_pin"] for p in rows) == 9
    assert sum(p["is_new"] for p in rows) == 8
    assert sum(1 for p in rows if p["contents_it"]) == 6
    assert len(data["categories"]) == 9
    assert len(data["occasions"]) == 7
    assert len(data["recipients"]) == 5
    for kind in ("categories", "occasions", "recipients"):
        assert all(t["name_en"] and t["name_it"] for t in data[kind])
    nonreturn = {p["category"] for p in rows if not p["returnable"]}
    assert nonreturn == {"fiori", "pasticceria", "gastronomia"}


def test_full_placeholder_load_then_second_run_creates_nothing():
    out = StringIO()
    call_command("seed_demo_catalogue", "--images=placeholder", stdout=out)
    assert Product.objects.count() == 52
    assert Product.objects.filter(active=True, is_demo=True).count() == 52
    assert Category.objects.count() == 9
    assert Occasion.objects.count() == 7
    assert Recipient.objects.count() == 5
    assert Variant.objects.filter(is_default=True).count() == 52
    assert not Variant.objects.filter(sku="DEMO-043").exists()
    assert Variant.objects.filter(compare_at_price__isnull=False).count() == 3
    assert Product.objects.filter(is_bestseller_pin=True).count() == 9
    assert Product.objects.filter(is_new=True).count() == 8
    assert Category.objects.get(slug="fiori").products.count() == 5
    assert Category.objects.get(slug="fiori").name_en == "Flowers"
    assert Occasion.objects.get(slug="grazie").image.name == ""
    assert ProductImage.objects.count() >= 52
    again = StringIO()
    call_command("seed_demo_catalogue", "--images=placeholder", stdout=again)
    assert "products created: 0" in again.getvalue()
    assert "terms created: 0" in again.getvalue()
    assert Product.objects.count() == 52


def test_created_at_is_backdated_unless_new(small_data):
    loader.load(images_mode="placeholder")
    prices = ActivityLog.objects.filter(action="catalogue.price_changed")
    assert {row.data["source"]["kind"] for row in prices} == {"system"}
    old = Product.objects.get(variants__sku="DEMO-001")
    new = Product.objects.get(variants__sku="DEMO-048")
    assert not new.is_new  # DEMO-048 is a "top" box
    assert (new.created_at - old.created_at).days == 0  # both 60 days old
    assert (Product.objects.get(variants__sku="DEMO-004").created_at - old.created_at).days == 0
    from django.utils import timezone

    assert (timezone.now() - old.created_at).days >= 59


def test_download_mode_uses_the_fetcher(small_data):
    fetcher = FakeImageFetcher(_png())
    report = loader.load(images_mode="download", fetcher=fetcher)
    assert report.images_downloaded == len(fetcher.calls) > 0
    assert report.images_placeholder == 0
    assert all(u.startswith("https://images.unsplash.com/") for u in fetcher.calls)
    assert Product.objects.filter(active=True).count() == 3


def test_failed_download_falls_back_to_placeholder_per_image(small_data):
    first_url = small_data["products"][0]["images"][0]["url"]
    fetcher = FakeImageFetcher(_png(), fail={first_url})
    report = loader.load(images_mode="download", fetcher=fetcher)
    assert report.images_placeholder >= 1
    assert report.images_downloaded >= 1
    assert any("download failed" in p for p in report.problems)
    assert Product.objects.filter(active=True).count() == 3


def test_refused_download_bytes_fall_back_to_placeholder(small_data):
    report = loader.load(images_mode="download", fetcher=FakeImageFetcher(b"<svg></svg>"))
    assert report.images_downloaded == 0
    assert report.images_placeholder > 0
    assert Product.objects.filter(active=True).count() == 3


def test_images_none_keeps_products_inactive_then_next_run_adds_photos(small_data):
    loader.load(images_mode="none")
    assert Product.objects.count() == 3
    assert not Product.objects.filter(active=True).exists()
    assert not ProductImage.objects.exists()
    report = loader.load(images_mode="placeholder")
    assert report.products_created == 0
    assert report.products_existing == 3
    assert Product.objects.filter(active=True).count() == 3


def test_remove_deletes_only_demo_products(small_data, owner, category):
    loader.load(images_mode="placeholder")
    own = products.create_product(actor=owner, category=category, name_it="Mio", price="5.00")
    call_command("seed_demo_catalogue", "--remove", "--yes", stdout=StringIO())
    assert list(Product.objects.values_list("pk", flat=True)) == [own.pk]
    assert not ProductImage.objects.filter(product__is_demo=True).exists()


def test_remove_asks_before_deleting(small_data, monkeypatch):
    loader.load(images_mode="none")
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    call_command("seed_demo_catalogue", "--remove", stdout=StringIO())
    assert Product.objects.count() == 3
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    call_command("seed_demo_catalogue", "--remove", stdout=StringIO())
    assert Product.objects.count() == 0


def test_yes_without_remove_is_an_error():
    with pytest.raises(CommandError):
        call_command("seed_demo_catalogue", "--yes")


def test_seed_runs_as_system():
    assert loader.SYSTEM is SYSTEM


def test_interrupted_photo_run_is_finished_by_the_next_run(small_data, monkeypatch):
    real = loader.images.add_product_image
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(loader.images, "add_product_image", flaky)
    with pytest.raises(RuntimeError):
        loader.load(images_mode="placeholder")
    half = Product.objects.get(variants__sku=small_data["products"][0]["sku"])
    assert ProductImage.objects.filter(product=half).count() == 1 and not half.active
    monkeypatch.setattr(loader.images, "add_product_image", real)
    report = loader.load(images_mode="placeholder")
    half.refresh_from_db()
    assert ProductImage.objects.filter(product=half).count() == 2 and half.active
    assert report.products_activated >= 1
    assert Product.objects.filter(active=True).count() == 3
    again = loader.load(images_mode="placeholder")
    assert again.products_activated == 0 and ProductImage.objects.filter(product=half).count() == 2


def _jpeg(colour=(200, 160, 120)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (120, 150), colour).save(out, format="JPEG")
    return out.getvalue()


def test_refresh_images_replaces_placeholders_of_demo_products_only(small_data, owner, category):
    loader.load(images_mode="placeholder")
    own = products.create_product(actor=owner, category=category, name_it="Mio", price="5.00")
    from apps.catalogue.services import images as image_services

    mine = image_services.add_product_image(own, io.BytesIO(_png()), actor=owner)
    before = set(ProductImage.objects.filter(product__is_demo=True).values_list("pk", flat=True))
    fetcher = FakeImageFetcher(_jpeg())
    report = loader.refresh_demo_images(fetcher=fetcher)
    assert report.products_refreshed == 3 and not report.problems
    after = set(ProductImage.objects.filter(product__is_demo=True).values_list("pk", flat=True))
    assert after and not (after & before), "every old demo photo is replaced"
    for row in small_data["products"]:
        product = Variant.objects.get(sku=row["sku"]).product
        assert product.images.count() == len(row["images"]) and product.active
    assert ProductImage.objects.filter(pk=mine.pk).exists(), "owner photos are never touched"
    assert len(fetcher.calls) == len(set(fetcher.calls)), "each URL is downloaded once"
    assert report.terms_refreshed >= 1


def test_refresh_keeps_old_photos_when_a_download_fails(small_data):
    loader.load(images_mode="placeholder")
    row = small_data["products"][0]
    product = Variant.objects.get(sku=row["sku"]).product
    before = list(product.images.values_list("pk", flat=True))
    report = loader.refresh_demo_images(
        fetcher=FakeImageFetcher(_jpeg(), fail={row["images"][-1]["url"]})
    )
    assert list(product.images.values_list("pk", flat=True)) == before
    assert any(row["sku"] in p and "photos kept" in p for p in report.problems)
    assert product.active


def test_refresh_keeps_old_photos_when_the_bytes_are_refused(small_data):
    loader.load(images_mode="placeholder")
    before = set(ProductImage.objects.values_list("pk", flat=True))
    report = loader.refresh_demo_images(fetcher=FakeImageFetcher(b"<svg></svg>"))
    assert set(ProductImage.objects.values_list("pk", flat=True)) == before
    assert report.products_refreshed == 0 and report.problems


def test_refresh_flag_and_remove_do_not_mix():
    with pytest.raises(CommandError):
        call_command("seed_demo_catalogue", "--refresh-images", "--remove", stdout=StringIO())
