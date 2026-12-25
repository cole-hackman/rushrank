"""POST /votes: when a vote must not be recorded, and that one voter is one row.

docs/SECURITY.md: "A locked or ended session accepts no votes." These call the
route itself, so they hold whatever the SQL underneath it looks like.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from python_server import audit, main, routes, services

pytestmark = pytest.mark.integration


@pytest.fixture
def wired(db_manager, monkeypatch):
    for module in (routes, services, audit):
        monkeypatch.setattr(module, "get_db", lambda: db_manager)
    monkeypatch.setattr(routes.limiter, "enabled", False)

    async def no_broadcast(*args, **kwargs):
        return None

    # No sockets are connected in a test; keep the manager out of it.
    for name in dir(routes.ws_manager):
        if name.startswith("broadcast"):
            monkeypatch.setattr(routes.ws_manager, name, no_broadcast)
    return db_manager


def _request() -> Request:
    return Request({
        "type": "http", "method": "POST", "path": "/api/v1/votes", "headers": [],
        "client": ("203.0.113.9", 1234), "query_string": b"", "app": main.app,
    })


async def _vote(seeded, user_id=None, choice="YES", **extra):
    body = {"round_id": str(seeded["round"]), "pnm_id": str(seeded["pnm_a"]), "choice": choice, **extra}
    return await routes.create_vote(
        _request(), body, current_user={"user_id": str(user_id or seeded["user"]), "email": "x@test.local"}
    )


async def _votes(db, seeded):
    return await db.fetch(
        "SELECT voter_user_id, value, favorite FROM votes WHERE round_id = $1", seeded["round"]
    )


async def _session(db, seeded, locked: bool, ended: bool = False):
    await db.execute(
        """INSERT INTO sessions (id, round_id, join_code, locked, started_at, ended_at)
           VALUES ($1, $2, 'LOCK01', $3, NOW(), CASE WHEN $4 THEN NOW() END)""",
        uuid.uuid4(), seeded["round"], locked, ended,
    )


async def test_a_locked_session_accepts_no_votes(seeded, wired, db):
    await _session(db, seeded, locked=True)

    with pytest.raises(HTTPException) as refused:
        await _vote(seeded)

    assert refused.value.status_code == 409
    assert await _votes(db, seeded) == []


async def test_unlocking_lets_votes_through_again(seeded, wired, db):
    await _session(db, seeded, locked=True)
    await db.execute("UPDATE sessions SET locked = false WHERE round_id = $1", seeded["round"])

    await _vote(seeded)

    assert [row["value"] for row in await _votes(db, seeded)] == ["YES"]


@pytest.mark.parametrize("status", ["ENDED", "DRAFT"])
async def test_a_round_that_is_not_active_accepts_no_votes(seeded, wired, db, status):
    await db.execute("UPDATE voting_rounds SET status = $1 WHERE id = $2", status, seeded["round"])

    with pytest.raises(HTTPException) as refused:
        await _vote(seeded)

    assert refused.value.status_code == 400
    assert await _votes(db, seeded) == []


async def test_someone_outside_the_chapter_cannot_vote(seeded, wired, db):
    stranger = uuid.uuid4()
    await db.execute("INSERT INTO users (id, email) VALUES ($1, 'stranger@test.local')", stranger)

    with pytest.raises(HTTPException) as refused:
        await _vote(seeded, user_id=stranger)

    assert refused.value.status_code == 403
    assert await _votes(db, seeded) == []


async def test_voting_again_changes_the_vote_instead_of_adding_one(seeded, wired, db):
    await _vote(seeded, choice="YES")
    await _vote(seeded, choice="NO")

    rows = await _votes(db, seeded)
    assert [(row["voter_user_id"], row["value"]) for row in rows] == [(seeded["user"], "NO")]


async def test_an_unknown_choice_is_refused(seeded, wired, db):
    with pytest.raises(HTTPException) as refused:
        await _vote(seeded, choice="MAYBE")

    assert refused.value.status_code == 400
    assert await _votes(db, seeded) == []
