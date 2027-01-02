"""The public sign-up with a photo: the photo never costs the sign-up."""

from __future__ import annotations

import io
import json

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image

from python_server import main, photos, routes, services

pytestmark = pytest.mark.integration

STORED = "https://store.test/pnm/new.jpg"


def jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "navy").save(out, "JPEG")
    return out.getvalue()


@pytest.fixture
def stored(db_manager, monkeypatch):
    """Storage is replaced: collects (pnm_id, bytes) for each photo kept."""
    for module in (routes, services):
        monkeypatch.setattr(module, "get_db", lambda: db_manager)
    monkeypatch.setattr(routes.limiter, "enabled", False)
    kept = []

    async def save(pnm_id, data):
        kept.append((pnm_id, data))
        return STORED

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(routes.upload_service, "save_pnm_photo", save)
    monkeypatch.setattr(routes.pnm_service, "generate_qr_code", nothing)
    return kept


def details(**more) -> str:
    # A prospect, so that sign-up starts no background work on this connection.
    return json.dumps({"name": "Walk Up", "email": "walkup@test.local", "stage": "prospect", **more})


async def send(chapter, **parts):
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(f"/api/v1/public/chapters/{chapter}/intake-with-photo", **parts)


async def sign_ups(db):
    return [dict(r) for r in await db.fetch(
        "SELECT id::text, photo_url, owner_user_id, stage::text FROM pnms WHERE name = 'Walk Up'")]


async def test_a_good_photo_is_kept_on_the_new_pnm_only(seeded, db, stored):
    res = await send(seeded["chapter"], data={"data": details()}, files={"file": ("me.jpg", jpeg(), "image/jpeg")})

    assert res.status_code == 200, res.text
    [row] = await sign_ups(db)
    assert res.json() == {"id": row["id"], "photo_saved": True}
    assert row["photo_url"] == STORED
    assert [pnm_id for pnm_id, _ in stored] == [row["id"]]
    assert await db.fetchval("SELECT count(*) FROM pnms WHERE photo_url = $1", STORED) == 1


async def test_a_file_that_is_no_photo_still_signs_him_up(seeded, db, stored):
    res = await send(seeded["chapter"], data={"data": details()}, files={"file": ("me.jpg", b"<html>", "image/jpeg")})

    [row] = await sign_ups(db)
    assert (res.status_code, res.json()) == (200, {"id": row["id"], "photo_saved": False})
    assert row["photo_url"] is None and stored == []


async def test_reading_stops_at_the_limit_and_he_is_still_signed_up(seeded, db, stored):
    sent = 0

    async def endless():
        nonlocal sent
        yield (b'--b\r\nContent-Disposition: form-data; name="data"\r\n\r\n' + details().encode()
               + b'\r\n--b\r\nContent-Disposition: form-data; name="file"; filename="me.jpg"\r\n\r\n')
        for _ in range(1000):  # 64 MB, if anyone reads it all
            sent += 65536
            yield b"x" * 65536

    res = await send(seeded["chapter"], content=endless(),
                     headers={"Content-Type": "multipart/form-data; boundary=b"})

    [row] = await sign_ups(db)
    assert (res.status_code, res.json()) == (200, {"id": row["id"], "photo_saved": False})
    assert row["photo_url"] is None and stored == []
    assert sent < photos.MAX_UPLOAD_BYTES + 1024 * 1024


@pytest.mark.parametrize("error", [HTTPException(502, "down"), RuntimeError("boom")])
async def test_failed_storage_still_signs_him_up(seeded, db, stored, monkeypatch, error):
    async def down(*args):
        raise error

    monkeypatch.setattr(routes.upload_service, "save_pnm_photo", down)
    res = await send(seeded["chapter"], data={"data": details()}, files={"file": ("me.jpg", jpeg(), "image/jpeg")})

    [row] = await sign_ups(db)
    assert (res.status_code, res.json()) == (200, {"id": row["id"], "photo_saved": False})
    assert row["photo_url"] is None


async def test_the_photo_is_optional(seeded, db, stored):
    # files= with no file name keeps the request a form without a file in it.
    res = await send(seeded["chapter"], files={"data": (None, details())})
    [row] = await sign_ups(db)
    assert (res.status_code, res.json()) == (200, {"id": row["id"], "photo_saved": False})


async def test_a_visitor_cannot_set_what_the_plain_form_refuses(seeded, stored, monkeypatch):
    handed = []

    async def create(pnm_data, chapter_id):
        handed.append(pnm_data)
        raise HTTPException(418)

    monkeypatch.setattr(routes.pnm_service, "create_pnm", create)
    await send(seeded["chapter"], files={"data": (None, details(
        photo_url="https://elsewhere.test/a.jpg", owner_user_id=str(seeded["user"]), stage="bid"))})
    [pnm] = handed
    assert (pnm.photo_url, pnm.owner_user_id, pnm.stage.value) == (None, None, "pnm")


@pytest.mark.parametrize("data, status", [("{", 422), ('{"email": "a@test.local"}', 422), (None, 400)])
async def test_bad_details_save_nobody(seeded, db, stored, data, status):
    before = await db.fetchval("SELECT count(*) FROM pnms")
    parts = {"file": ("me.jpg", jpeg(), "image/jpeg")}
    if data is not None:
        parts = {"data": (None, data), **parts}
    res = await send(seeded["chapter"], files=parts)
    assert res.status_code == status, res.text
    assert await db.fetchval("SELECT count(*) FROM pnms") == before and stored == []


async def test_an_unknown_chapter_is_refused(seeded, db, stored):
    res = await send("00000000-0000-0000-0000-0000000000ff", files={"data": (None, details())})
    assert res.status_code == 404
    assert await sign_ups(db) == []
