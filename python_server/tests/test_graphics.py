"""Share cards: the right picture, rendered without stalling the server."""

import asyncio
from io import BytesIO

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


async def test_card_uses_the_photo_when_one_loads(monkeypatch):
    async def red_photo(url):
        return Image.new("RGB", (800, 1000), (200, 0, 0))

    monkeypatch.setattr(graphics, "_load_remote_image", red_photo)
    data = await graphics.compose_pnm_card(photo_url="https://photos.test/a.jpg", **CARD)

    # Top of the card is untouched photo; the text overlay sits at the bottom.
    assert Image.open(BytesIO(data)).convert("RGB").getpixel((540, 10)) == (200, 0, 0)


async def test_rendering_does_not_block_the_event_loop(monkeypatch):
    """One backend instance serves every vote and socket on this loop.

    Rendering used to run on it, so each card froze the server for as long as
    the card took. Make the render slow and check other work still gets turns.
    """
    real_render = graphics._render_pnm_card

    def slow_render(*args):
        import time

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
