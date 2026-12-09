import io

import pytest
from PIL import Image

from apps.core.imaging import THUMB_SIZE, ImageRejected, normalize_image


def _file(size=(100, 50), fmt="PNG", mode="RGB", exif=None) -> io.BytesIO:
    buf = io.BytesIO()
    kwargs = {"exif": exif} if exif is not None else {}
    Image.new(mode, size, (10, 120, 200) if mode == "RGB" else (10, 120, 200, 90)).save(
        buf, format=fmt, **kwargs
    )
    buf.seek(0)
    return buf


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "GIF", "WEBP"])
def test_all_allowed_formats_become_webp(fmt):
    result = normalize_image(_file(fmt=fmt), max_side=1600, max_pixels=1_000_000)
    assert _open(result.main).format == "WEBP" and _open(result.thumb).format == "WEBP"
    assert (result.width, result.height) == (100, 50)
    assert _open(result.thumb).size == THUMB_SIZE


def test_long_side_is_limited_and_small_images_are_not_enlarged():
    big = normalize_image(_file(size=(400, 200)), max_side=100, max_pixels=1_000_000)
    assert (big.width, big.height) == (100, 50)
    small = normalize_image(_file(size=(40, 20)), max_side=100, max_pixels=1_000_000)
    assert (small.width, small.height) == (40, 20)


def test_pixel_limit_is_strict_and_checked_before_decoding(monkeypatch):
    loaded: list[int] = []
    real_load = Image.Image.load
    monkeypatch.setattr(Image.Image, "load", lambda self, *a: loaded.append(1) or real_load(self))
    exact, over = _file(size=(100, 100)), _file(size=(101, 100))
    loaded.clear()
    normalize_image(exact, max_side=1600, max_pixels=10_000)  # == limit: accepted
    assert loaded  # the accepted image was decoded
    loaded.clear()
    with pytest.raises(ImageRejected):
        normalize_image(over, max_side=1600, max_pixels=10_000)
    assert loaded == []  # refused from the header, pixels never decoded


@pytest.mark.parametrize(
    "payload",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40,
        b"hello world, not an image",
        b"\xff\xd8\xff" + b"garbage" * 10,  # JPEG signature, broken body
        b"",
    ],
)
def test_rejects_svg_heic_text_and_broken_files(payload):
    with pytest.raises(ImageRejected):
        normalize_image(io.BytesIO(payload), max_side=1600, max_pixels=1_000_000)


def test_truncated_png_is_rejected():
    data = _file(size=(200, 200)).getvalue()
    with pytest.raises(ImageRejected):
        normalize_image(io.BytesIO(data[: len(data) // 2]), max_side=1600, max_pixels=1_000_000)


def test_exif_orientation_is_applied_and_metadata_dropped():
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees
    exif[0x010F] = "SecretCam"
    result = normalize_image(
        _file(size=(100, 50), fmt="JPEG", exif=exif), max_side=1600, max_pixels=1_000_000
    )
    assert (result.width, result.height) == (50, 100)
    assert b"SecretCam" not in result.main and len(_open(result.main).getexif()) == 0


def test_transparency_is_kept():
    result = normalize_image(_file(mode="RGBA"), max_side=1600, max_pixels=1_000_000)
    assert _open(result.main).mode == "RGBA"


def _mpo(size=(120, 90)) -> io.BytesIO:
    """A multi-picture JPEG as phones write it: Pillow re-opens it as format MPO."""
    first = Image.new("RGB", size, (200, 30, 30))
    second = Image.new("RGB", size, (30, 30, 200))
    buf = io.BytesIO()
    first.save(buf, format="MPO", save_all=True, append_images=[second])
    buf.seek(0)
    assert Image.open(io.BytesIO(buf.getvalue())).format == "MPO"
    return buf


def test_mpo_phone_jpeg_is_accepted_and_only_the_first_picture_is_used():
    result = normalize_image(_mpo(), max_side=1600, max_pixels=1_000_000)
    main = _open(result.main).convert("RGB")
    assert (result.width, result.height) == (120, 90)
    red, _green, blue = main.getpixel((60, 45))
    assert red > blue  # first frame (red), not the second (blue)


def test_mpo_over_the_pixel_limit_is_refused_before_decoding():
    with pytest.raises(ImageRejected):
        normalize_image(_mpo((200, 200)), max_side=1600, max_pixels=10_000)


def test_big_jpeg_is_decoded_at_reduced_scale_but_ends_the_same_size():
    result = normalize_image(
        _file(size=(6400, 4800), fmt="JPEG"), max_side=1600, max_pixels=40_000_000
    )
    assert (result.width, result.height) == (1600, 1200)
