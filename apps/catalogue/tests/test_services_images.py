"""T11 at service level: upload rules, limit, concurrency, EXIF; image order and alt."""

import io
import threading

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from PIL import Image

from apps.catalogue.errors import ImageRejectedError, LimitError
from apps.catalogue.models import ProductImage
from apps.catalogue.services import images
from apps.catalogue.services.prices import FROM_PRODUCT

pytestmark = pytest.mark.django_db


def test_upload_is_reencoded_to_webp_with_thumb_and_random_names(owner, make_product, make_upload):
    product = make_product()
    big = images.add_product_image(product, make_upload(size=(3000, 2000), fmt="JPEG"), actor=owner)
    other = images.add_product_image(product, make_upload(), actor=owner)
    with Image.open(big.image) as main:
        assert main.format == "WEBP" and max(main.size) == 1600
    with Image.open(big.thumb) as thumb:
        assert thumb.format == "WEBP" and thumb.size == (480, 600)
    assert (big.width, big.height) == (1600, 1067)
    assert big.image.name.startswith(f"catalogue/products/{product.pk}/")
    assert big.image.name.endswith(".webp") and big.thumb.name.endswith("_card.webp")
    assert big.image.name != other.image.name
    assert (big.sort, other.sort) == (0, 1)


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>',
        b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 40,
        b"just text renamed to jpg",
        b"",
    ],
)
def test_svg_heic_text_and_empty_refused(owner, make_product, payload):
    product = make_product()
    with pytest.raises(ImageRejectedError):
        images.add_product_image(product, SimpleUploadedFile("x.jpg", payload), actor=owner)
    assert not ProductImage.objects.exists()


def test_oversize_file_and_too_many_pixels_refused(owner, make_product, make_upload, settings):
    product = make_product()
    settings.PRODUCT_IMAGE_MAX_BYTES = 100
    with pytest.raises(ImageRejectedError):
        images.add_product_image(product, make_upload(size=(200, 200)), actor=owner)
    settings.PRODUCT_IMAGE_MAX_BYTES = 12 * 1024 * 1024
    settings.IMAGE_MAX_PIXELS = 1000
    with pytest.raises(ImageRejectedError):
        images.add_product_image(product, make_upload(size=(100, 100)), actor=owner)


def test_exif_including_gps_is_stripped(owner, make_product, make_upload):
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (45.0, 30.0, 0.0)
    upload = make_upload(size=(50, 50), fmt="JPEG", exif=exif)
    assert b"SecretCam" in upload.read()
    upload.seek(0)
    image = images.add_product_image(make_product(), upload, actor=owner)
    with image.image.open("rb") as f:
        data = f.read()
    assert b"SecretCam" not in data and b"GPS" not in data
    with Image.open(io.BytesIO(data)) as out:
        assert len(out.getexif()) == 0


def test_seventh_image_refused(owner, make_product, make_upload, settings):
    product = make_product()
    for _ in range(settings.PRODUCT_IMAGES_MAX):
        images.add_product_image(product, make_upload(), actor=owner)
    with pytest.raises(LimitError):
        images.add_product_image(product, make_upload(), actor=owner)
    assert ProductImage.objects.filter(product=product).count() == 6


@pytest.mark.django_db(transaction=True)
def test_two_parallel_uploads_at_five_end_with_six(owner, make_product, make_upload):
    product = make_product()
    for _ in range(5):
        images.add_product_image(product, make_upload(), actor=owner)
    results: list[str] = []

    def worker() -> None:
        try:
            images.add_product_image(product, make_upload(), actor=owner)
            results.append("ok")
        except LimitError:
            results.append("limit")
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["limit", "ok"]
    assert ProductImage.objects.filter(product=product).count() == 6


def test_move_alt_and_delete_with_variant_image(
    owner, make_product, make_upload, django_capture_on_commit_callbacks
):
    from apps.catalogue.models import Variant
    from apps.catalogue.services import variants

    product = make_product()
    a, b, c = (images.add_product_image(product, make_upload(), actor=owner) for _ in range(3))
    images.move_image(c, "up", actor=owner)
    order = list(ProductImage.objects.filter(product=product).values_list("pk", flat=True))
    assert order == [a.pk, c.pk, b.pk]
    images.move_image(a, "up", actor=owner)  # first stays first
    images.update_image_alt(a, actor=owner, alt_it="Rosa", alt_en="Rose")
    assert ProductImage.objects.get(pk=a.pk).alt_en == "Rose"
    variants.update_variant(product.variants.get(), actor=owner, source=FROM_PRODUCT, image=b)
    name = b.image.name
    storage = b.image.storage
    with django_capture_on_commit_callbacks(execute=True):
        images.delete_image(b, actor=owner)
    assert Variant.objects.get(product=product).image_id is None
    assert not storage.exists(name)


def test_alt_text_and_order_changes_are_logged(owner, staff, make_product, photo):
    from apps.audit.models import ActivityLog

    product = make_product()
    first, second = photo(product), photo(product)
    images.update_image_alt(first, actor=staff, alt_it="Rosa")
    images.update_image_alt(first, actor=staff, alt_it="Rosa")  # unchanged: no row
    images.move_image(second, "up", actor=staff)
    rows = ActivityLog.objects.filter(object_id=str(product.pk))
    updated = rows.get(action="catalogue.image_updated")
    assert updated.data == {"image_id": first.pk, "fields": ["alt_it"]}  # no text in the log
    moved = rows.get(action="catalogue.image_moved")
    assert moved.data == {"image_id": second.pk, "direction": "up"}
