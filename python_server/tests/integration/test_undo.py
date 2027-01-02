"""Undoing mistakes: remove a member, undo a check-in, delete a note."""

from __future__ import annotations

import asyncio
import uuid

import asyncpg
import pytest
from fastapi import BackgroundTasks, HTTPException
from starlette.requests import Request

from python_server import audit, auth, main, routes, services, websocket
from python_server.database import DatabaseManager
from python_server.models import NoteCreate

pytestmark = pytest.mark.integration


@pytest.fixture
def wired(db_manager, monkeypatch):
    for module in (routes, services, audit, main):
        monkeypatch.setattr(module, "get_db", lambda: db_manager)
    monkeypatch.setattr(routes.limiter, "enabled", False)
    return db_manager


@pytest.fixture
async def people(seeded, db):
    """One user per role in the seeded chapter, and an admin of another chapter."""
    ids = {"admin": seeded["user"], "other_chapter": uuid.uuid4()}
    await db.execute("INSERT INTO chapters (id, name) VALUES ($1, 'Other Chapter')", ids["other_chapter"])
    for who, role, chapter in (("exec", "exec", seeded["chapter"]), ("member", "member", seeded["chapter"]),
                               ("author", "member", seeded["chapter"]), ("observer", "observer", seeded["chapter"]),
                               ("outsider", "admin", ids["other_chapter"])):
        ids[who] = uuid.uuid4()
        await db.execute("INSERT INTO users (id, email) VALUES ($1, $2)", ids[who], f"{who}@test.local")
        await db.execute("INSERT INTO memberships (user_id, chapter_id, role) VALUES ($1, $2, $3)",
                         ids[who], chapter, role)
    return ids


def me(uid) -> dict:
    return {"user_id": str(uid), "email": "x@test.local"}


async def refused(call, status):
    with pytest.raises(HTTPException) as exc:
        await call
    assert exc.value.status_code == status
    return exc.value.detail


# --- remove a member ---------------------------------------------------------

async def membership(db, uid, chapter):
    return await db.fetchval("SELECT id::text FROM memberships WHERE user_id = $1 AND chapter_id = $2", uid, chapter)


async def remove(db, seeded, people, who, target, chapter=None):
    mid = await membership(db, people[target], chapter or seeded["chapter"])
    return await routes.remove_member(mid, chapter_id=str(seeded["chapter"]), current_user=me(people[who]))


@pytest.mark.parametrize("who", ["exec", "member", "observer", "outsider"])
async def test_only_an_admin_of_the_chapter_removes_members(seeded, people, wired, db, who):
    await refused(remove(db, seeded, people, who, "author"), 403)
    assert await membership(db, people["author"], seeded["chapter"])


async def test_nobody_removes_himself_or_another_chapters_member(seeded, people, wired, db):
    await refused(remove(db, seeded, people, "admin", "admin"), 409)
    await refused(remove(db, seeded, people, "admin", "outsider", chapter=people["other_chapter"]), 404)
    await refused(routes.remove_member(str(uuid.uuid4()), chapter_id=str(seeded["chapter"]),
                                       current_user=me(people["admin"])), 404)
    assert await membership(db, people["admin"], seeded["chapter"])
    assert await membership(db, people["outsider"], people["other_chapter"])


async def test_removal_keeps_his_history_and_frees_what_he_held(seeded, people, wired, db):
    him = people["member"]
    await db.execute("UPDATE voting_rounds SET status = 'ACTIVE' WHERE id = $1", seeded["round"])
    await db.execute("INSERT INTO round_pnms (round_id, pnm_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                     seeded["round"], seeded["pnm_a"])
    vote = {"round_id": str(seeded["round"]), "pnm_id": str(seeded["pnm_a"]), "choice": "YES"}
    await cast(vote, him)
    await db.execute("INSERT INTO pnm_notes (pnm_id, author_user_id, body) VALUES ($1, $2, 'Good guy')",
                     seeded["pnm_a"], him)
    await db.execute("UPDATE pnms SET owner_user_id = $2 WHERE id = $1", seeded["pnm_a"], him)
    await db.execute("UPDATE pnms SET owner_user_id = $2 WHERE id = $1", seeded["pnm_b"], people["author"])
    await db.execute("""INSERT INTO bid_lists (chapter_id, source_round_id, name, locked_by, locked_at)
                        VALUES ($1, $2, 'Bids', $3, now())""", seeded["chapter"], seeded["round"], him)
    results = await routes.get_round_results(str(seeded["round"]), current_user=me(people["admin"]))

    await remove(db, seeded, people, "admin", "member")

    assert await membership(db, him, seeded["chapter"]) is None
    assert await db.fetchval("SELECT count(*) FROM users WHERE id = $1", him) == 1
    assert await db.fetchval("SELECT count(*) FROM pnm_notes WHERE author_user_id = $1", him) == 1
    assert await routes.get_round_results(str(seeded["round"]), current_user=me(people["admin"])) == results
    assert await db.fetchval("SELECT owner_user_id FROM pnms WHERE id = $1", seeded["pnm_a"]) is None
    assert await db.fetchval("SELECT owner_user_id FROM pnms WHERE id = $1", seeded["pnm_b"]) == people["author"]
    assert await db.fetchval("SELECT locked_by FROM bid_lists WHERE chapter_id = $1", seeded["chapter"]) is None

    # His very next request and vote are refused.
    await refused(routes.get_pnm(str(seeded["pnm_a"]), current_user=me(him)), 403)
    await refused(cast(vote, him), 403)
    entry = await db.fetchrow("SELECT actor_user_id, before::text FROM audit_log WHERE action = 'membership.remove'")
    assert entry["actor_user_id"] == people["admin"] and "member@test.local" in entry["before"]


async def cast(vote, uid):
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b"",
                       "client": ("203.0.113.9", 1), "app": main.app})
    return await routes.create_vote(request, vote, BackgroundTasks(), current_user=me(uid))


async def test_his_open_live_session_is_closed_and_only_his(seeded, people, wired, db, monkeypatch):
    class Socket:
        def __init__(self):
            self.closed = None

        async def close(self, code):
            self.closed = code

    manager = websocket.ConnectionManager()
    monkeypatch.setattr(routes, "ws_manager", manager)
    session, elsewhere = str(uuid.uuid4()), str(uuid.uuid4())
    await db.execute("INSERT INTO sessions (id, round_id, join_code, started_at) VALUES ($1::uuid, $2, 'ABC123', now())",
                     session, seeded["round"])
    his, his_elsewhere, someone = Socket(), Socket(), Socket()
    await manager.connect(his, session, str(people["member"]))
    await manager.connect(his_elsewhere, elsewhere, str(people["member"]))
    await manager.connect(someone, session, str(people["author"]))

    await remove(db, seeded, people, "admin", "member")

    assert (his.closed, his_elsewhere.closed, someone.closed) == (4403, None, None)
    assert manager.active_connections[session].keys() == {someone}


async def test_a_removed_member_is_not_remembered(seeded, people, wired, db):
    auth._observer_cache.set(str(people["member"]), False)
    await remove(db, seeded, people, "admin", "member")
    assert auth._observer_cache.get(str(people["member"])) is None


async def test_two_admins_cannot_remove_each_other(fresh_db_url, monkeypatch):
    """Needs two real connections, so it commits and then cleans up after itself."""
    pool = await asyncpg.create_pool(fresh_db_url, min_size=2, max_size=4)
    for module in (routes, services, audit):
        monkeypatch.setattr(module, "get_db", lambda: DatabaseManager(pool))
    chapter, a, b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    try:
        await pool.execute("INSERT INTO chapters (id, name) VALUES ($1, 'Race')", chapter)
        for uid in (a, b):
            await pool.execute("INSERT INTO users (id, email) VALUES ($1, $2)", uid, f"{uid}@test.local")
        for _ in range(5):
            await pool.execute("""INSERT INTO memberships (user_id, chapter_id, role) VALUES ($1, $3, 'admin'), ($2, $3, 'admin')
                                  ON CONFLICT DO NOTHING""", a, b, chapter)
            ids = {r["user_id"]: str(r["id"]) for r in await pool.fetch(
                "SELECT id, user_id FROM memberships WHERE chapter_id = $1", chapter)}
            outcomes = await asyncio.gather(
                routes.remove_member(ids[b], chapter_id=str(chapter), current_user=me(a)),
                routes.remove_member(ids[a], chapter_id=str(chapter), current_user=me(b)),
                return_exceptions=True,
            )
            assert [type(o) is HTTPException for o in outcomes].count(True) == 1, outcomes
            assert await pool.fetchval("SELECT count(*) FROM memberships WHERE chapter_id = $1", chapter) == 1
    finally:
        await pool.execute("DELETE FROM audit_log WHERE chapter_id = $1", chapter)
        await pool.execute("DELETE FROM chapters WHERE id = $1", chapter)
        await pool.execute("DELETE FROM users WHERE id = ANY($1::uuid[])", [a, b])
        await pool.close()


# --- undo a check-in ---------------------------------------------------------

async def undo(seeded, uid, event=None, pnm=None):
    return await routes.undo_check_in(str(event or seeded["event"]), str(pnm or seeded["pnm_a"]), current_user=me(uid))


@pytest.mark.parametrize("who", ["admin", "exec", "member"])
async def test_a_check_in_can_be_undone_and_done_again(seeded, people, wired, db, who):
    # Nobody is recorded as having checked him in: a self check-in looks like this.
    await db.execute("INSERT INTO event_attendance (event_id, pnm_id) VALUES ($1, $2), ($1, $3)",
                     seeded["event"], seeded["pnm_a"], seeded["pnm_b"])
    await undo(seeded, people[who])
    left = await db.fetch("SELECT pnm_id FROM event_attendance WHERE event_id = $1", seeded["event"])
    assert [r["pnm_id"] for r in left] == [seeded["pnm_b"]]
    assert "Alice" in await db.fetchval("SELECT before::text FROM audit_log WHERE action = 'attendance.remove'")
    await refused(undo(seeded, people[who]), 404)
    await db.execute("INSERT INTO event_attendance (event_id, pnm_id) VALUES ($1, $2)", seeded["event"], seeded["pnm_a"])


async def test_undo_is_refused_to_observers_and_other_chapters(seeded, people, wired, db):
    await db.execute("INSERT INTO event_attendance (event_id, pnm_id) VALUES ($1, $2)", seeded["event"], seeded["pnm_a"])
    await refused(undo(seeded, people["observer"]), 403)
    await refused(undo(seeded, people["outsider"]), 403)
    theirs = uuid.uuid4()
    await db.execute("INSERT INTO events (id, chapter_id, name, date) VALUES ($1, $2, 'Theirs', now())",
                     theirs, people["other_chapter"])
    await refused(undo(seeded, people["outsider"], event=theirs), 404)
    await refused(undo(seeded, people["admin"], event=uuid.uuid4()), 404)
    assert await db.fetchval("SELECT count(*) FROM event_attendance") == 1


# --- delete a note -----------------------------------------------------------

@pytest.fixture
async def notes(seeded, people, wired):
    """An anonymous note and a signed one, both by `author`."""
    out = {}
    for key, anonymous in (("anonymous", True), ("signed", False)):
        note = await routes.create_note(
            str(seeded["pnm_a"]), NoteCreate(pnm_id=str(seeded["pnm_a"]), body=key, anonymous=anonymous),
            current_user=me(people["author"]))
        assert note.can_delete
        out[key] = note.id
    return out


async def can_delete(seeded, uid):
    return {n.body: n.can_delete for n in await routes.list_notes(str(seeded["pnm_a"]), current_user=me(uid))}


async def test_can_delete_is_only_for_admins_and_the_author(seeded, people, notes):
    yes, no = {"anonymous": True, "signed": True}, {"anonymous": False, "signed": False}
    assert await can_delete(seeded, people["author"]) == yes
    assert await can_delete(seeded, people["admin"]) == yes
    for who in ("exec", "member", "observer"):
        assert await can_delete(seeded, people[who]) == no


@pytest.mark.parametrize("who", ["author", "admin"])
async def test_the_author_and_admins_delete_notes(seeded, people, notes, db, who):
    await routes.delete_note(notes["anonymous"], current_user=me(people[who]))
    assert await db.fetchval("SELECT array_agg(body) FROM pnm_notes") == ["signed"]
    # Who wrote an anonymous note must not turn up in the activity log either.
    assert await db.fetchval("SELECT count(*) FROM audit_log") == 0


async def test_others_cannot_delete_a_note(seeded, people, notes, db):
    for who in ("exec", "member", "observer", "outsider"):
        await refused(routes.delete_note(notes["anonymous"], current_user=me(people[who])), 403)
    # Nor the author once he only observes, or has left.
    await db.execute("UPDATE memberships SET role = 'observer' WHERE user_id = $1", people["author"])
    await refused(routes.delete_note(notes["signed"], current_user=me(people["author"])), 403)
    assert await can_delete(seeded, people["author"]) == {"anonymous": False, "signed": False}
    await db.execute("DELETE FROM memberships WHERE user_id = $1", people["author"])
    await refused(routes.delete_note(notes["signed"], current_user=me(people["author"])), 403)
    assert await db.fetchval("SELECT count(*) FROM pnm_notes") == 2
