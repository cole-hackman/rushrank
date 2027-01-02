"""Editing a PNM's details and photo from his page."""

from __future__ import annotations

import io
import json
import uuid

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from PIL import Image

from python_server import audit, routes, services
from python_server.models import PNMUpdate

pytestmark = pytest.mark.integration


@pytest.fixture
def wired(db_manager, monkeypatch):
    for module in (routes, services, audit):
        monkeypatch.setattr(module, "get_db", lambda: db_manager)
    return db_manager


@pytest.fixture
async def people(seeded, db):
    """One user per role in the seeded chapter, and an admin of another chapter."""
    ids = {"admin": seeded["user"]}
    other = uuid.uuid4()
    await db.execute("INSERT INTO chapters (id, name) VALUES ($1, 'Other Chapter')", other)
    for role, chapter in (("exec", seeded["chapter"]), ("member", seeded["chapter"]),
                          ("observer", seeded["chapter"]), ("outsider", other)):
        ids[role] = uuid.uuid4()
        await db.execute("INSERT INTO users (id, email) VALUES ($1, $2)", ids[role], f"{role}@test.local")
        await db.execute("INSERT INTO memberships (user_id, chapter_id, role) VALUES ($1, $2, $3)",
                         ids[role], chapter, "admin" if role == "outsider" else role)
    return ids


def me(uid) -> dict:
    return {"user_id": str(uid), "email": "x@test.local"}


async def edit(seeded, who, **fields):
    return await routes.edit_pnm(str(seeded["pnm_a"]), PNMUpdate(**fields), current_user=me(who))


async def row(db, seeded, key="pnm_a"):
    return dict(await db.fetchrow(
        "SELECT name, email::text, phone, major, hometown, year, fun_fact, photo_url FROM pnms WHERE id = $1",
        seeded[key]))


@pytest.mark.parametrize("role", ["admin", "exec", "member"])
async def test_only_the_fields_sent_change(seeded, people, wired, db, role):
    await db.execute(
        """UPDATE pnms SET email = 'a@test.local', phone = '555', hometown = 'Bend', year = '1st',
                  fun_fact = 'Someone', photo_url = 'https://img.test/a.jpg' WHERE id = $1""", seeded["pnm_a"])
    before = await row(db, seeded)

    result = await edit(seeded, people[role], major="  Biology ", phone="")
    assert await row(db, seeded) == {**before, "major": "Biology", "phone": None}
    assert result["pnm"].major == "Biology" and result["pnm"].hometown == "Bend"
    assert result["warning"] is None

    await edit(seeded, people[role], fun_fact="Someone else")
    assert (await row(db, seeded))["fun_fact"] == "Someone else"


@pytest.mark.parametrize("role", ["observer", "outsider"])
async def test_observers_and_other_chapters_are_refused(seeded, people, wired, db, role, monkeypatch):
    monkeypatch.setattr(routes.upload_service, "save_pnm_photo", None)  # must not be reached
    before = await row(db, seeded)
    with pytest.raises(HTTPException) as exc:
        await edit(seeded, people[role], name="Changed")
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        await send_photo(seeded, people[role], photo())
    assert exc.value.status_code == 403
    assert await row(db, seeded) == before


@pytest.mark.parametrize("fields", [{"name": "   "}, {"name": None}, {"email": "not-an-email"}, {"major": "x" * 1001}])
async def test_bad_values_are_refused(seeded, people, wired, db, fields):
    before = await row(db, seeded)
    with pytest.raises(HTTPException) as exc:
        await edit(seeded, people["member"], **fields)
    assert exc.value.status_code == 400
    assert await row(db, seeded) == before


async def test_a_shared_email_is_saved_with_a_warning(seeded, people, wired, db):
    await db.execute("UPDATE pnms SET email = 'same@test.local' WHERE id = $1", seeded["pnm_b"])
    result = await edit(seeded, people["member"], email="Same@Test.local")
    assert "Duplicates" in result["warning"] and "Bob Example" in result["warning"]
    assert (await row(db, seeded))["email"] == "Same@Test.local"
    # Nothing to say about an edit that leaves the email alone.
    assert (await edit(seeded, people["member"], major="Art"))["warning"] is None


async def test_the_activity_log_names_the_fields_and_not_the_values(seeded, people, wired, db):
    await edit(seeded, people["member"], name="Alice Example", phone="805-555-0100", hometown="Bend")
    [entry] = await db.fetch("SELECT * FROM audit_log WHERE action = 'pnm.update'")
    assert json.loads(entry["after"]) == {"name": "Alice Example", "fields": ["hometown", "phone"]}
    assert entry["actor_user_id"] == people["member"]
    assert "805" not in str(dict(entry))

    await edit(seeded, people["member"], hometown="Bend")  # nothing changed, nothing to record
    assert await db.fetchval("SELECT COUNT(*) FROM audit_log WHERE action = 'pnm.update'") == 1


def photo(fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 40), "blue").save(out, fmt)
    return out.getvalue()


async def send_photo(seeded, who, data: bytes, filename="me.png"):
    tasks = BackgroundTasks()
    result = await routes.upload_pnm_photo(
        str(seeded["pnm_a"]), background_tasks=tasks,
        file=UploadFile(io.BytesIO(data), filename=filename), current_user=me(who))
    await tasks()
    return result


async def test_a_new_photo_replaces_only_the_photo(seeded, people, wired, db, monkeypatch):
    saved, removed = [], []

    async def save(pnm_id, jpeg):
        saved.append(jpeg)
        return f"https://store.test/pnm/{pnm_id}/{len(saved)}.jpg"

    async def remove(pnm_id, url):
        removed.append(url)

    monkeypatch.setattr(routes.upload_service, "save_pnm_photo", save)
    monkeypatch.setattr(routes.upload_service, "remove_pnm_photo", remove)
    await db.execute("UPDATE pnms SET fun_fact = 'Someone', photo_url = 'https://store.test/old.jpg' WHERE id = $1",
                     seeded["pnm_a"])
    before = await row(db, seeded)

    result = await send_photo(seeded, people["member"], photo())
    assert result.photo_url.endswith("/1.jpg")
    assert await row(db, seeded) == {**before, "photo_url": result.photo_url}
    assert Image.open(io.BytesIO(saved[0])).format == "JPEG"
    assert removed == ["https://store.test/old.jpg"]
    assert json.loads(await db.fetchval("SELECT after FROM audit_log WHERE action = 'pnm.update'"))["fields"] == ["photo"]


async def test_a_fake_or_oversized_photo_is_refused_and_the_old_one_stays(seeded, people, wired, db, monkeypatch):
    monkeypatch.setattr(routes.upload_service, "save_pnm_photo", None)
    await db.execute("UPDATE pnms SET photo_url = 'https://store.test/old.jpg' WHERE id = $1", seeded["pnm_a"])
    for data, status in ((b"<html>not a photo</html>", 400), (b"\xff" * (8 * 1024 * 1024 + 1), 413)):
        with pytest.raises(HTTPException) as exc:
            await send_photo(seeded, people["member"], data, filename="me.jpg")
        assert exc.value.status_code == status
    assert (await row(db, seeded))["photo_url"] == "https://store.test/old.jpg"
