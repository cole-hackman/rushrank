"""What an uploaded photo has to be, and what is kept of it."""

import io

import pytest
from PIL import Image

from python_server import photos


def encoded(fmt="JPEG", size=(40, 30), color="red", mode="RGB", **save):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, fmt, **save)
    return out.getvalue()


def opened(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_the_three_formats_are_accepted_and_come_out_as_jpeg(fmt):
    cleaned = opened(photos.clean_photo(encoded(fmt)))
    assert cleaned.format == "JPEG"
    assert cleaned.size == (40, 30)


@pytest.mark.parametrize("data", [
    b"",
    b"not an image",
    b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
    encoded("GIF"),
    encoded("BMP"),
    encoded("JPEG", size=(400, 400))[:200],  # cut short
])
def test_anything_else_is_refused_whatever_it_is_called(data):
    with pytest.raises(photos.PhotoRejected):
        photos.clean_photo(data)


def test_too_many_bytes_or_pixels_are_refused(monkeypatch):
    with pytest.raises(photos.PhotoRejected, match="8 MB"):
        photos.clean_photo(b"\xff" * (photos.MAX_UPLOAD_BYTES + 1))
    monkeypatch.setattr(photos, "MAX_DECODED_PIXELS", 1000)
    with pytest.raises(photos.PhotoRejected, match="too many pixels"):
        photos.clean_photo(encoded("PNG"))


def test_a_large_photo_is_scaled_down_and_keeps_its_shape():
    cleaned = opened(photos.clean_photo(encoded(size=(4000, 3000))))
    assert cleaned.size == (1600, 1200)


def test_it_is_turned_upright_and_loses_its_location():
    exif = Image.Exif()
    exif[0x0112] = 6  # the camera was held sideways
    exif[0x010F] = "Phone Maker"
    exif[0x8825] = {1: "N"}  # GPS latitude reference
    source = encoded(size=(40, 30), exif=exif)
    assert opened(source).getexif().get_ifd(0x8825)

    data = photos.clean_photo(source)
    assert opened(data).size == (30, 40)
    assert dict(opened(data).getexif()) == {}
    assert b"Phone Maker" not in data


def test_see_through_areas_become_white_not_black():
    cleaned = opened(photos.clean_photo(encoded("PNG", mode="RGBA", color=(0, 0, 0, 0))))
    assert min(cleaned.getpixel((5, 5))) > 250
