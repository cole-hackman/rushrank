"""Turning an uploaded file into a photo that is safe to keep.

What arrives is a file somebody picked on a phone, and on the public form
somebody nobody knows. It is decoded and written out again as a plain JPEG, so
what is stored is always a picture, never a renamed something else, and carries
none of the camera's notes about where it was taken.
"""
from __future__ import annotations

import io
import threading

from PIL import Image, ImageOps

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_SIDE = 1600
# A phone's largest mode is about 50 megapixels. A small file can claim far
# more than that and take all the memory the server has to unpack.
MAX_PIXELS = 50_000_000
# What may be unpacked at full size. JPEGs are read at reduced size first, so
# only a PNG or WebP meets this one.
MAX_DECODED_PIXELS = 25_000_000

_ONE_AT_A_TIME = threading.Lock()


class PhotoRejected(ValueError):
    """Not a photo we keep. The message is written for the person who sent it."""


class PhotoTooBig(PhotoRejected):
    """More bytes than MAX_UPLOAD_BYTES."""


def clean_photo(data: bytes) -> bytes:
    """The photo as an upright JPEG of at most MAX_SIDE pixels, without metadata.

    Blocking: call it with asyncio.to_thread.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise PhotoTooBig("That photo is over 8 MB. Choose a smaller one.")
    try:
        with _ONE_AT_A_TIME:
            return _reencode(data)
    except PhotoRejected:
        raise
    except Exception as exc:  # Pillow raises many types on a damaged file
        raise PhotoRejected("That file is not a photo we can read. Use a JPEG, PNG or WebP.") from exc


def _reencode(data: bytes) -> bytes:
    with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
        full = image.width * image.height
        # For a JPEG this makes the decoder skip detail we would throw away.
        image.draft("RGB", (MAX_SIDE, MAX_SIDE))
        if full > MAX_PIXELS or image.width * image.height > MAX_DECODED_PIXELS:
            raise PhotoRejected("That photo has too many pixels. Choose a smaller one.")
        # Colors of a wide-gamut phone photo are only right with its profile.
        profile = image.info.get("icc_profile") if image.mode == "RGB" else None
        photo = ImageOps.exif_transpose(image)
        photo.thumbnail((MAX_SIDE, MAX_SIDE))
        if "A" in photo.getbands() or "transparency" in photo.info:
            photo = photo.convert("RGBA")
            flat = Image.new("RGB", photo.size, "white")
            flat.paste(photo, mask=photo.getchannel("A"))
            photo = flat
        out = io.BytesIO()
        photo.convert("RGB").save(out, "JPEG", quality=85, icc_profile=profile, exif=b"")
        return out.getvalue()
