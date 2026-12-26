import io
import struct

import pytest
from PIL import Image, ImageOps

from apps.core.imaging import ImageRejected, normalize_banner


def _file(img: Image.Image, fmt="PNG", **kw) -> io.BytesIO:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kw)
    buf.seek(0)
    return buf


def _run(img, small_side=960, max_side=1920, fmt="PNG", **kw):
    return normalize_banner(
        _file(img, fmt, **kw), max_side=max_side, small_side=small_side, max_pixels=10_000_000
    )


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize("value", [0, 255])
def test_luma_of_a_plain_image(value):
    assert _run(Image.new("RGB", (90, 60), (value,) * 3)).luma == [value] * 9


def test_luma_of_a_split_image_is_row_by_row():
    img = Image.new("RGB", (90, 60), (0, 0, 0))
    img.paste((255, 255, 255), (0, 0, 30, 60))
    assert _run(img).luma == [255, 0, 0] * 3


def test_alpha_is_flattened_on_white():
    out = _run(Image.new("RGBA", (90, 60), (0, 0, 0, 0)))
    main = _open(out.main)
    assert main.format == "WEBP" and main.mode == "RGB"
    assert out.luma == [255] * 9


def test_source_size_and_small_copy():
    out = _run(Image.new("RGB", (400, 200)), max_side=100, small_side=50)
    assert (out.width, out.height) == (400, 200)
    assert _open(out.main).size == (100, 50) and _open(out.small).size == (50, 25)
    assert _run(Image.new("RGB", (40, 20)), small_side=None).small is None


def test_camera_rotation_swaps_the_source_size():
    exif = Image.Exif()
    exif[0x0112] = 6
    out = _run(Image.new("RGB", (80, 40)), fmt="JPEG", exif=exif)
    assert (out.width, out.height) == (40, 80)
    assert _open(out.main).size == (40, 80) and not _open(out.main).getexif()


def test_bad_and_oversized_files_are_refused():
    for data in (b"<svg/>", b"\x89PNG\r\n\x1a\nbroken"):
        with pytest.raises(ImageRejected):
            normalize_banner(io.BytesIO(data), max_side=10, small_side=None, max_pixels=100)
    with pytest.raises(ImageRejected):
        normalize_banner(
            _file(Image.new("RGB", (20, 20))), max_side=10, small_side=None, max_pixels=100
        )


@pytest.mark.parametrize("error", [MemoryError, struct.error])
def test_decoder_failures_are_refusals(monkeypatch, error):
    def boom(*args, **kwargs):
        raise error("boom")

    monkeypatch.setattr(ImageOps, "exif_transpose", boom)
    with pytest.raises(ImageRejected):
        _run(Image.new("RGB", (40, 20)))
