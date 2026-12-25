"""Bulk archive: same access rules, without a query per PNM."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from python_server import audit, live_round, models, routes, services

pytestmark = pytest.mark.integration


class _Counting:
    """The transaction-bound manager, counting statements."""

    def __init__(self, inner):
        self.inner = inner
        self.statements = 0

    async def execute_query(self, query, *args):
        self.statements += 1
        return await self.inner.execute_query(query, *args)

    async def execute_one(self, query, *args):
        self.statements += 1
        return await self.inner.execute_one(query, *args)

    async def execute_command(self, query, *args):
        self.statements += 1
        return await self.inner.execute_command(query, *args)


@pytest.fixture
def counting(db_manager, monkeypatch):
    manager = _Counting(db_manager)
    for module in (routes, services, audit, live_round):
        monkeypatch.setattr(module, "get_db", lambda: manager)
    return manager


async def _add_pnms(db, chapter_id, count):
    ids = [uuid.uuid4() for _ in range(count)]
    await db.executemany(
        "INSERT INTO pnms (id, chapter_id, name) VALUES ($1, $2, $3)",
        [(pnm_id, chapter_id, f"PNM {n}") for n, pnm_id in enumerate(ids)],
    )
    return [str(i) for i in ids]


async def _other_chapter_pnm(db):
    chapter, pnm = uuid.uuid4(), uuid.uuid4()
    await db.execute("INSERT INTO chapters (id, name) VALUES ($1, 'Other Chapter')", chapter)
    await db.execute(
        "INSERT INTO pnms (id, chapter_id, name) VALUES ($1, $2, 'Not Yours')", pnm, chapter
    )
    return str(pnm)


async def _archived(db, pnm_ids):
    rows = await db.fetch(
        "SELECT archived FROM pnms WHERE id = ANY($1::uuid[])", pnm_ids
    )
    return [row["archived"] for row in rows]


async def test_archives_every_pnm_with_a_fixed_number_of_statements(db, seeded, counting):
    pnm_ids = await _add_pnms(db, seeded["chapter"], 20)
    user = {"user_id": str(seeded["user"])}

    result = await routes.bulk_archive_pnms(
        models.BulkArchiveRequest(pnm_ids=pnm_ids, archived=True), current_user=user
    )

    assert result.success
    assert await _archived(db, pnm_ids) == [True] * 20
    # One lookup, one admin check, one update, one audit row. The lookup and
    # the admin check used to run once per PNM.
    assert counting.statements <= 4


async def test_unarchives(db, seeded, counting):
    pnm_ids = await _add_pnms(db, seeded["chapter"], 3)
    await db.execute("UPDATE pnms SET archived = true WHERE id = ANY($1::uuid[])", pnm_ids)

    await routes.bulk_archive_pnms(
        models.BulkArchiveRequest(pnm_ids=pnm_ids, archived=False),
        current_user={"user_id": str(seeded["user"])},
    )

    assert await _archived(db, pnm_ids) == [False] * 3


async def test_a_member_cannot_archive(db, seeded, counting):
    member = uuid.uuid4()
    await db.execute("INSERT INTO users (id, email) VALUES ($1, 'member@test.local')", member)
    await db.execute(
        "INSERT INTO memberships (user_id, chapter_id, role) VALUES ($1, $2, 'member')",
        member, seeded["chapter"],
    )
    pnm_ids = [str(seeded["pnm_a"]), str(seeded["pnm_b"])]

    with pytest.raises(HTTPException) as denied:
        await routes.bulk_archive_pnms(
            models.BulkArchiveRequest(pnm_ids=pnm_ids, archived=True),
            current_user={"user_id": str(member)},
        )

    assert denied.value.status_code == 403
    assert await _archived(db, pnm_ids) == [False, False]


async def test_another_chapters_pnm_stops_the_whole_request(db, seeded, counting):
    mine = str(seeded["pnm_a"])
    theirs = await _other_chapter_pnm(db)

    with pytest.raises(HTTPException) as denied:
        await routes.bulk_archive_pnms(
            models.BulkArchiveRequest(pnm_ids=[mine, theirs], archived=True),
            current_user={"user_id": str(seeded["user"])},
        )

    assert denied.value.status_code == 403
    assert await _archived(db, [mine, theirs]) == [False, False]


async def test_an_unknown_pnm_stops_the_whole_request(db, seeded, counting):
    mine = str(seeded["pnm_a"])
    missing = str(uuid.uuid4())

    with pytest.raises(HTTPException) as not_found:
        await routes.bulk_archive_pnms(
            models.BulkArchiveRequest(pnm_ids=[mine, missing], archived=True),
            current_user={"user_id": str(seeded["user"])},
        )

    assert not_found.value.status_code == 404
    assert missing in not_found.value.detail
    assert await _archived(db, [mine]) == [False]


async def test_the_first_bad_id_decides_the_error(db, seeded, counting):
    theirs = await _other_chapter_pnm(db)
    missing = str(uuid.uuid4())
    user = {"user_id": str(seeded["user"])}

    with pytest.raises(HTTPException) as first:
        await routes.bulk_archive_pnms(
            models.BulkArchiveRequest(pnm_ids=[theirs, missing], archived=True), current_user=user
        )
    with pytest.raises(HTTPException) as second:
        await routes.bulk_archive_pnms(
            models.BulkArchiveRequest(pnm_ids=[missing, theirs], archived=True), current_user=user
        )

    assert (first.value.status_code, second.value.status_code) == (403, 404)


async def test_a_malformed_id_is_refused_when_its_turn_comes(db, seeded, counting):
    mine = str(seeded["pnm_a"])
    theirs = await _other_chapter_pnm(db)
    missing = str(uuid.uuid4())
    user = {"user_id": str(seeded["user"])}

    async def status(pnm_ids):
        with pytest.raises(HTTPException) as refused:
            await routes.bulk_archive_pnms(
                models.BulkArchiveRequest(pnm_ids=pnm_ids, archived=True), current_user=user
            )
        return refused.value.status_code

    assert await status([mine, "not-a-uuid"]) == 400
    assert await status([theirs, "not-a-uuid"]) == 403
    assert await status([missing, "not-a-uuid"]) == 404
    assert await _archived(db, [mine]) == [False]


async def test_ids_in_any_letter_case_and_repeated_ids_are_accepted(db, seeded, counting):
    mine = str(seeded["pnm_a"])

    await routes.bulk_archive_pnms(
        models.BulkArchiveRequest(pnm_ids=[mine.upper(), mine], archived=True),
        current_user={"user_id": str(seeded["user"])},
    )

    assert await _archived(db, [mine]) == [True]
