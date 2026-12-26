"""Exports download PNM photos only from places photos are meant to live."""

from __future__ import annotations

import asyncio
from io import BytesIO

import httpx
import pytest
from PIL import Image

from python_server import graphics, photo_fetch, slideshow

STORAGE = "https://project.supabase.test"
PHOTO = f"{STORAGE}/storage/v1/object/public/pnm-photos/pnm/1/me.jpg"

_RealAsyncClient = httpx.AsyncClient


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", STORAGE)
    monkeypatch.delenv("PHOTO_HOSTS", raising=False)


def _jpeg() -> bytes:
    out = BytesIO()
    Image.new("RGB", (40, 50), (200, 0, 0)).save(out, format="JPEG")
    return out.getvalue()


class _Body(httpx.AsyncByteStream):
    """A response body that arrives in pieces, as one does over a real connection."""

    def __init__(self, data: bytes, piece: int = 512):
        self.pieces = [data[i:i + piece] for i in range(0, len(data), piece)]

    async def __aiter__(self):
        for piece in self.pieces:
            yield piece


def _ok(data: bytes, **headers) -> httpx.Response:
    return httpx.Response(200, stream=_Body(data), headers=headers)


@pytest.fixture
def web(monkeypatch):
    """A stand-in for the network. `web.reply` answers; `web.asked` lists the URLs."""

    class Web:
        asked: list[str] = []
        reply = staticmethod(lambda request: _ok(_jpeg()))

        def __call__(self, request):
            self.asked.append(str(request.url))
            return self.reply(request)

    web = Web()
    web.asked = []
    monkeypatch.setattr(
        photo_fetch.httpx, "AsyncClient",
        lambda **kw: _RealAsyncClient(transport=httpx.MockTransport(web), **kw),
    )
    return web


def test_a_photo_in_this_projects_storage_is_allowed():
    assert photo_fetch.photo_url_allowed(PHOTO)
    assert photo_fetch.photo_url_allowed(f"  {PHOTO}  ")
    assert photo_fetch.photo_url_allowed(PHOTO.replace("project.supabase.test", "PROJECT.Supabase.Test"))
    assert photo_fetch.photo_url_allowed(f"{STORAGE}:443/storage/v1/object/public/pnm-photos/a.jpg")


@pytest.mark.parametrize("name", ["IMG 1234.jpg", "me (1).jpeg", "josé.png", "a..b.jpg", "a%20b.jpg"])
def test_file_names_people_really_upload_are_allowed(name):
    assert photo_fetch.photo_url_allowed(f"{STORAGE}/storage/v1/object/public/pnm-photos/pnm/1/{name}")


@pytest.mark.parametrize("url", [
    None,
    "",
    "not a url",
    "https://elsewhere.test/storage/v1/object/public/pnm-photos/a.jpg",
    "https://192.0.2.10/storage/v1/object/public/pnm-photos/a.jpg",
    "https://[2001:db8::1]/storage/v1/object/public/pnm-photos/a.jpg",
    # The right host, but not its storage.
    f"{STORAGE}/auth/v1/settings",
    f"{STORAGE}/",
    f"{STORAGE}/storage/v1/object/../../../auth/v1/settings",
    f"{STORAGE}/storage/v1/object/%2e%2e/%2e%2e/%2e%2e/auth/v1/settings",
    f"{STORAGE}/storage/v1/object/..%2f..%2f..%2fauth/v1/settings",
    f"{STORAGE}/storage/v1/object/..\\..\\auth/v1/settings",
    f"{STORAGE}/storage/v1/object/..%5c..%5cauth/v1/settings",
    f"{STORAGE}/storage/v1/object/./public/a.jpg",
    f"{STORAGE}/x/../storage/v1/object/public/a.jpg",
    # Looks like the right host at a glance.
    "https://project.supabase.test.elsewhere.test/storage/v1/object/public/a.jpg",
    "https://project.supabase.test@elsewhere.test/storage/v1/object/public/a.jpg",
    "https://someone@project.supabase.test/storage/v1/object/public/a.jpg",
    "https://elsewhere.test/?x=https://project.supabase.test/storage/v1/object/public/a.jpg",
    "https://elsewhere.test/#https://project.supabase.test/storage/v1/object/public/a.jpg",
    # Same host, different scheme or port.
    "http://project.supabase.test/storage/v1/object/public/a.jpg",
    "http://project.supabase.test:443/storage/v1/object/public/a.jpg",
    "https://project.supabase.test:8443/storage/v1/object/public/a.jpg",
    "https://project.supabase.test:0/storage/v1/object/public/a.jpg",
    "https://project.supabase.test:notaport/storage/v1/object/public/a.jpg",
    # Not web links at all.
    "file:///storage/v1/object/public/a.jpg",
    "ftp://project.supabase.test/storage/v1/object/public/a.jpg",
    "data:image/png;base64,AAAA",
    "//project.supabase.test/storage/v1/object/public/a.jpg",
])
def test_anything_else_is_refused(url):
    assert not photo_fetch.photo_url_allowed(url)


def test_nothing_is_allowed_when_storage_is_not_configured(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL")
    assert not photo_fetch.photo_url_allowed(PHOTO)


@pytest.mark.parametrize("configured", [f"{STORAGE}/", f"{STORAGE}//", f" {STORAGE} "])
def test_a_trailing_slash_in_the_setting_changes_nothing(monkeypatch, configured):
    """Links saved while the setting had a trailing slash carry a doubled one."""
    monkeypatch.setenv("SUPABASE_URL", configured)
    assert photo_fetch.photo_url_allowed(PHOTO)
    assert photo_fetch.photo_url_allowed(f"{STORAGE}//storage/v1/object/public/pnm-photos/pnm/1/me.jpg")
    assert not photo_fetch.photo_url_allowed(f"{STORAGE}//auth/v1/settings")


def test_a_setting_with_a_base_path_keeps_it(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://gateway.test/base/")
    assert photo_fetch.photo_url_allowed("https://gateway.test/base/storage/v1/object/public/pnm-photos/a.jpg")
    assert not photo_fetch.photo_url_allowed("https://gateway.test/storage/v1/object/public/pnm-photos/a.jpg")
    assert not photo_fetch.photo_url_allowed("https://gateway.test/other/storage/v1/object/public/a.jpg")


def test_a_local_storage_stack_works_for_development(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:54321/")
    assert photo_fetch.photo_url_allowed("http://127.0.0.1:54321/storage/v1/object/public/pnm-photos/a.jpg")
    assert not photo_fetch.photo_url_allowed("http://127.0.0.1:8000/storage/v1/object/public/pnm-photos/a.jpg")


def test_extra_hosts_can_be_allowed_over_https_only(monkeypatch):
    monkeypatch.setenv("PHOTO_HOSTS", "photos.school.test, Directory.School.Test")
    assert photo_fetch.photo_url_allowed("https://photos.school.test/people/1.jpg")
    assert photo_fetch.photo_url_allowed("https://directory.school.test/1.jpg")
    assert not photo_fetch.photo_url_allowed("http://photos.school.test/people/1.jpg")
    assert not photo_fetch.photo_url_allowed("https://photos.school.test:8443/people/1.jpg")
    assert not photo_fetch.photo_url_allowed("https://other.school.test/people/1.jpg")
    assert not photo_fetch.photo_url_allowed("https://elsewhere.test/photos.school.test/1.jpg")


def test_an_extra_host_is_matched_by_name_whatever_its_links_look_like(monkeypatch):
    monkeypatch.setenv("PHOTO_HOSTS", "files.school.test, xn--bcher-kva.test")
    # Some hosts put an encoded slash in the file part of the link.
    assert photo_fetch.photo_url_allowed("https://files.school.test/v0/b/x/o/pnm%2Fa.jpg?alt=media")
    assert photo_fetch.photo_url_allowed("https://xn--bcher-kva.test/a.jpg")
    assert photo_fetch.photo_url_allowed("https://bücher.test/a.jpg")
    assert not photo_fetch.photo_url_allowed("https://someone@files.school.test/a.jpg")


async def test_an_allowed_photo_is_downloaded(web):
    assert await photo_fetch.fetch_photo(PHOTO) == _jpeg()
    assert web.asked == [PHOTO]


async def test_a_refused_link_is_never_requested(web, caplog):
    with pytest.raises(photo_fetch.PhotoNotAllowed):
        await photo_fetch.fetch_photo("https://elsewhere.test/people/1.jpg?token=abc")

    assert web.asked == []
    # The log names the host, which is what someone needs to allow it, and
    # nothing else from the link.
    assert "elsewhere.test" in caplog.text
    assert "token" not in caplog.text and "people" not in caplog.text


@pytest.mark.parametrize("url", ["https://[bad/a.jpg", "https://a\x1bb.test/a.jpg", "https://" + "h" * 5000 + ".test/a.jpg"])
async def test_an_odd_link_is_refused_and_logged_safely(web, caplog, url):
    with pytest.raises(photo_fetch.PhotoNotAllowed):
        await photo_fetch.fetch_photo(url)

    assert web.asked == []
    assert "Photo link refused" in caplog.text
    assert "\x1b" not in caplog.text
    assert max(len(line) for line in caplog.text.splitlines()) < 400


async def test_a_redirect_is_not_followed(web):
    web.reply = lambda request: httpx.Response(302, headers={"location": "https://elsewhere.test/a.jpg"})

    with pytest.raises(httpx.HTTPError):
        await photo_fetch.fetch_photo(PHOTO)
    assert web.asked == [PHOTO]


@pytest.mark.parametrize("status", [206, 404, 500])
async def test_only_a_plain_success_counts(web, status):
    web.reply = lambda request: httpx.Response(status, content=_jpeg())
    with pytest.raises(httpx.HTTPError):
        await photo_fetch.fetch_photo(PHOTO)


async def test_an_oversized_download_is_cut_off(web, monkeypatch):
    monkeypatch.setattr(photo_fetch, "MAX_PHOTO_BYTES", 1000)
    web.reply = lambda request: _ok(b"x" * 5000)

    with pytest.raises(photo_fetch.PhotoTooLarge):
        await photo_fetch.fetch_photo(PHOTO)


async def test_the_photo_is_asked_for_uncompressed_and_refused_otherwise(web):
    """The size limit counts bytes as they arrive, so they must be the photo itself."""
    seen = {}

    def compressed(request):
        seen["accept-encoding"] = request.headers.get("accept-encoding")
        return _ok(b"\x1f\x8b" + b"x" * 50, **{"content-encoding": "gzip"})

    web.reply = compressed

    with pytest.raises(photo_fetch.PhotoNotAllowed):
        await photo_fetch.fetch_photo(PHOTO)
    assert seen["accept-encoding"] == "identity"


async def test_a_download_that_drags_on_is_abandoned(monkeypatch):
    async def never_finishes(url, timeout):
        await asyncio.sleep(2)

    monkeypatch.setattr(photo_fetch, "_download", never_finishes)

    with pytest.raises(asyncio.TimeoutError):
        await photo_fetch.fetch_photo(PHOTO, timeout=0.05)


CARD = dict(name="Alex Example", hometown="SLO", major="CS", year="Freshman", fun_fact=None)


async def test_a_share_card_uses_a_stored_photo(web):
    data = await graphics.compose_pnm_card(photo_url=PHOTO, **CARD)

    assert web.asked == [PHOTO]
    r, g, b = Image.open(BytesIO(data)).convert("RGB").getpixel((540, 10))
    assert r > 150 and g < 60 and b < 60


async def test_a_share_card_skips_a_photo_from_elsewhere(web):
    data = await graphics.compose_pnm_card(photo_url="https://elsewhere.test/a.jpg", **CARD)

    assert web.asked == []
    # The initials card: slate background, top row.
    assert Image.open(BytesIO(data)).convert("RGB").getpixel((0, 0)) == (30, 35, 45)


async def test_a_slide_deck_skips_a_photo_from_elsewhere(web):
    fetcher = slideshow.HttpPhotoFetcher()

    assert await fetcher.fetch(PHOTO) == _jpeg()
    with pytest.raises(photo_fetch.PhotoNotAllowed):
        await fetcher.fetch("https://elsewhere.test/a.jpg")
    assert web.asked == [PHOTO]
