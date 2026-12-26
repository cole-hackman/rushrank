"""Share cards: the right picture, rendered without stalling the server."""

import asyncio
import threading
import time
from io import BytesIO

import pytest
from PIL import Image

from python_server import graphics

CARD = dict(
    name="Alex Example",
    hometown="San Luis Obispo",
    major="Computer Science",
    year="Freshman",
    fun_fact="Rode a bike across the country",
)


async def test_card_without_a_photo_is_a_full_size_png():
    data = await graphics.compose_pnm_card(photo_url=None, **CARD)

    image = Image.open(BytesIO(data))
    assert image.format == "PNG"
    assert image.size == (graphics.W, graphics.H)
    # The fallback background is a vertical slate gradient, edge to edge.
    rgb = image.convert("RGB")
    assert rgb.getpixel((0, 0)) == rgb.getpixel((graphics.W - 1, 0)) == (30, 35, 45)


def _png(color, size=(800, 1000)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


async def test_card_uses_the_photo_when_one_loads(monkeypatch):
    async def red_photo(url):
        return _png((200, 0, 0))

    monkeypatch.setattr(graphics, "_fetch_photo_bytes", red_photo)
    data = await graphics.compose_pnm_card(photo_url="https://photos.test/a.jpg", **CARD)

    # Top of the card is untouched photo; the text overlay sits at the bottom.
    assert Image.open(BytesIO(data)).convert("RGB").getpixel((540, 10)) == (200, 0, 0)


@pytest.mark.parametrize("downloaded", [None, b"not an image"])
async def test_card_falls_back_when_the_photo_is_missing_or_unreadable(monkeypatch, downloaded):
    async def bad_photo(url):
        return downloaded

    monkeypatch.setattr(graphics, "_fetch_photo_bytes", bad_photo)
    data = await graphics.compose_pnm_card(photo_url="https://photos.test/a.jpg", **CARD)

    assert Image.open(BytesIO(data)).convert("RGB").getpixel((0, 0)) == (30, 35, 45)


async def test_cards_asked_for_together_decode_one_photo_at_a_time(monkeypatch):
    """A decoded phone photo is tens of megabytes; the server has little memory."""
    async def photo(url):
        return _png((0, 0, 200))

    real_decode = graphics._decode_photo
    decoding, peak = 0, 0
    lock = threading.Lock()

    def counting_decode(data):
        nonlocal decoding, peak
        with lock:
            decoding += 1
            peak = max(peak, decoding)
        time.sleep(0.05)
        try:
            return real_decode(data)
        finally:
            with lock:
                decoding -= 1

    real_render = graphics._render_pnm_card

    def render_holding_the_photo(*args):
        # The photo stays decoded for the whole render; count it until the end.
        nonlocal decoding
        with lock:
            decoding += 1
        try:
            return real_render(*args)
        finally:
            with lock:
                decoding -= 1

    monkeypatch.setattr(graphics, "_fetch_photo_bytes", photo)
    monkeypatch.setattr(graphics, "_decode_photo", counting_decode)
    monkeypatch.setattr(graphics, "_render_pnm_card", render_holding_the_photo)

    await asyncio.gather(*[
        graphics.compose_pnm_card(photo_url=f"https://photos.test/{n}.jpg", **CARD) for n in range(4)
    ])

    # One render at a time, each decoding its own photo inside it.
    assert peak <= 2


async def test_rendering_does_not_block_the_event_loop(monkeypatch):
    """One backend instance serves every vote and socket on this loop.

    Rendering used to run on it, so each card froze the server for as long as
    the card took. Make the render slow and check other work still gets turns.
    """
    real_render = graphics._render_pnm_card

    def slow_render(*args):
        time.sleep(0.3)
        return real_render(*args)

    monkeypatch.setattr(graphics, "_render_pnm_card", slow_render)

    ticks = 0

    async def other_work():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(other_work())
    try:
        await graphics.compose_pnm_card(photo_url=None, **CARD)
    finally:
        task.cancel()
    assert ticks >= 5
