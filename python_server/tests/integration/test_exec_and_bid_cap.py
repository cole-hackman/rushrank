"""Giving someone the exec role, and setting a bid cap."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from python_server import audit, bid_list, routes, services

pytestmark = pytest.mark.integration


@pytest.fixture
def wired(db_manager, monkeypatch):
    for module in (routes, services, audit, bid_list):
        monkeypatch.setattr(module, "get_db", lambda: db_manager)
    return db_manager


@pytest.fixture
async def people(seeded, db):
    ids = {"admin": seeded["user"]}
    for role in ("exec", "member", "observer"):
        ids[role] = uuid.uuid4()
        await db.execute("INSERT INTO users (id, email) VALUES ($1, $2)", ids[role], f"{role}@test.local")
        await db.execute("INSERT INTO memberships (user_id, chapter_id, role) VALUES ($1, $2, $3)",
                         ids[role], seeded["chapter"], role)
    return ids


def me(uid) -> dict:
    return {"user_id": str(uid), "email": "x@test.local"}


async def set_role(db, seeded, actor, target, role):
    mid = await db.fetchval("SELECT id::text FROM memberships WHERE user_id = $1", target)
    return await routes.update_membership_role(
        mid, {"role": role}, chapter_id=str(seeded["chapter"]), current_user=me(actor))


async def test_an_admin_can_make_someone_exec(seeded, people, wired, db):
    assert (await set_role(db, seeded, people["admin"], people["member"], "exec"))["role"] == "exec"
    chapter, role = await routes._require_admin_or_exec(me(people["member"]))
    assert (chapter, role) == (str(seeded["chapter"]), "exec")


async def test_an_exec_cannot_give_roles(seeded, people, wired, db):
    for target, role in (("member", "exec"), ("exec", "admin")):
        with pytest.raises(HTTPException) as exc:
            await set_role(db, seeded, people["exec"], people[target], role)
        assert exc.value.status_code == 403


async def test_the_last_admin_cannot_become_exec(seeded, people, wired, db):
    with pytest.raises(HTTPException) as exc:
        await set_role(db, seeded, people["admin"], people["admin"], "exec")
    assert exc.value.status_code == 409


@pytest.fixture
async def board(seeded, people, wired, db):
    """Three bids: one accepted, one offered, one not sent."""
    list_id = await db.fetchval(
        "INSERT INTO bid_lists (chapter_id, source_round_id, name) VALUES ($1, $2, 'Bids') RETURNING id",
        seeded["chapter"], seeded["round"])
    third = uuid.uuid4()
    await db.execute("INSERT INTO pnms (id, chapter_id, name) VALUES ($1, $2, 'Carl Example')", third, seeded["chapter"])
    for i, (pnm, outcome) in enumerate(((seeded["pnm_a"], "accepted"), (seeded["pnm_b"], "offered"), (third, "pending"))):
        await db.execute("""INSERT INTO bid_list_entries (bid_list_id, pnm_id, bucket, position, outcome)
                            VALUES ($1, $2, 'bid', $3, $4)""", list_id, pnm, i, outcome)
    return list_id


async def remaining(uid):
    return (await routes.get_my_bid_list(current_user=me(uid)))["outcomes"]["remaining"]


@pytest.mark.parametrize("who", ["admin", "exec"])
async def test_the_cap_changes_how_many_are_left(people, board, db, who):
    async def cap(value):
        return await routes.set_my_bid_cap(routes.BidCapRequest(bid_cap=value), current_user=me(people[who]))

    assert await remaining(people[who]) is None
    assert (await cap(5))["bid_cap"] == 5
    assert await remaining(people[who]) == 3
    # Also once it is final, and below what is already out.
    await db.execute("UPDATE bid_lists SET finalized_at = now()")
    await cap(1)
    assert await remaining(people[who]) == 0
    await cap(None)
    assert await remaining(people[who]) is None
    log = await db.fetch("SELECT before::text, after::text FROM audit_log WHERE action = 'bid_list.cap_change' ORDER BY created_at, id")
    assert len(log) == 3


@pytest.mark.parametrize("who", ["member", "observer"])
async def test_members_cannot_set_the_cap(people, board, db, who):
    with pytest.raises(HTTPException) as exc:
        await routes.set_my_bid_cap(routes.BidCapRequest(bid_cap=5), current_user=me(people[who]))
    assert exc.value.status_code == 403
    assert await db.fetchval("SELECT bid_cap FROM bid_lists") is None


async def test_there_has_to_be_a_list(people, wired):
    with pytest.raises(HTTPException) as exc:
        await routes.set_my_bid_cap(routes.BidCapRequest(bid_cap=5), current_user=me(people["admin"]))
    assert exc.value.status_code == 404


@pytest.mark.parametrize("value", [0, -1, 501, 2.5, "ten", True])
def test_a_cap_is_a_whole_number_from_1_to_500(value):
    with pytest.raises(ValidationError):
        routes.BidCapRequest(bid_cap=value)
    with pytest.raises(ValidationError):
        routes.CreateBidListRequest(source_round_id="r", name="n", bid_cap=value)


def test_leaving_the_cap_out_is_not_the_same_as_no_cap():
    with pytest.raises(ValidationError):
        routes.BidCapRequest()
