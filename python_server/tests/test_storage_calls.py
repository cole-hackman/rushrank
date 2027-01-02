"""Storage uploads use a synchronous client; they must not stall the server."""

import asyncio
import time

import pytest

from python_server import services


class _Bucket:
    def __init__(self, calls):
        self.calls = calls

    def upload(self, path, data, file_options=None):
        time.sleep(0.3)
        self.calls.append(("upload", path, data, file_options))
        return {"path": path}

    def remove(self, paths):
        self.calls.append(("remove", paths))
        return []

    def create_signed_upload_url(self, path):
        time.sleep(0.3)
        self.calls.append(("sign", path))
        return {"signedUrl": f"https://storage.test/sign/{path}"}


class _Storage:
    def __init__(self, calls):
        self.calls = calls

    def list_buckets(self):
        return [{"name": "qr-codes"}]

    def from_(self, bucket):
        self.calls.append(("bucket", bucket))
        return _Bucket(self.calls)


class _Client:
    def __init__(self, calls):
        self.storage = _Storage(calls)


@pytest.fixture
def storage(monkeypatch):
    calls = []
    monkeypatch.setenv("SUPABASE_URL", "https://project.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-key")
    monkeypatch.setattr(services, "create_client", lambda url, key: _Client(calls))
    return calls


async def _ticks_while(coro):
    """Run `coro` and count how many turns other work got meanwhile."""
    ticks = 0

    async def other_work():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(other_work())
    try:
        return await coro, ticks
    finally:
        task.cancel()


async def test_qr_code_upload_leaves_the_loop_free(storage):
    url, _ = await _ticks_while(services.PNMService().generate_qr_code("pnm-1"))
    _, ticks = await _ticks_while(services.PNMService().generate_qr_code("pnm-1"))

    assert url == "https://project.test/storage/v1/object/public/qr-codes/pnm-1.png"
    kind, path, data, options = next(c for c in storage if c[0] == "upload")
    assert path == "pnm-1.png" and data.startswith(b"\x89PNG")
    assert options == {"content-type": "image/png", "upsert": "true"}
    assert ticks >= 5


PHOTOS = "https://project.test/storage/v1/object/public/pnm-photos"


async def test_photo_upload_leaves_the_loop_free_and_names_the_file_itself(storage):
    service = services.UploadService()
    first, ticks = await _ticks_while(service.save_pnm_photo("pnm-1", b"jpeg-bytes"))
    second = await service.save_pnm_photo("pnm-1", b"jpeg-bytes")

    assert ticks >= 5
    # A new address each time, so no phone keeps showing the old picture.
    assert first != second
    assert first.startswith(f"{PHOTOS}/pnm/pnm-1/") and first.endswith(".jpg")
    path = first.removeprefix(f"{PHOTOS}/")
    assert ("upload", path, b"jpeg-bytes", {"content-type": "image/jpeg"}) in storage


async def test_only_this_pnms_own_old_photo_is_removed(storage):
    service = services.UploadService()
    await service.remove_pnm_photo("pnm-1", f"{PHOTOS}/pnm/pnm-1/old.jpg")
    for url in (None, "", "https://elsewhere.test/a.jpg", f"{PHOTOS}/pnm/pnm-2/his.jpg",
                f"{PHOTOS}/pnm/pnm-1/../pnm-2/his.jpg"):
        await service.remove_pnm_photo("pnm-1", url)
    assert [c for c in storage if c[0] == "remove"] == [("remove", ["pnm/pnm-1/old.jpg"])]


async def test_signed_upload_url_leaves_the_loop_free(storage):
    result, ticks = await _ticks_while(
        services.UploadService().create_signed_upload_url("pnm-1", "me.jpg")
    )

    assert result == {
        "path": "pnm/pnm-1/me.jpg",
        "signed_url": "https://storage.test/sign/pnm/pnm-1/me.jpg",
    }
    assert ticks >= 5
