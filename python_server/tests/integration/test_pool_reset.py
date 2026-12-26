"""The connection pool skips asyncpg's per-release reset statement."""

from __future__ import annotations

import pytest

from python_server import database

pytestmark = pytest.mark.integration


@pytest.fixture
async def pool(fresh_db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", fresh_db_url)
    pool = await database.get_db_pool()
    try:
        yield pool
    finally:
        await pool.close()


async def test_one_query_sends_one_statement(pool):
    """Each query used to be followed by a reset statement on release."""
    sent = []

    async with pool.acquire() as conn:
        conn.add_query_logger(lambda record: sent.append(record.query))
        await conn.fetchval("SELECT 1")
    # The logger stays on the connection, so a reset on release is recorded.

    assert sent == ["SELECT 1"]


async def test_a_transaction_left_open_is_rolled_back(pool):
    """Skipping the reset must not leak a half-done transaction to the next user."""
    async with pool.acquire() as conn:
        await conn.execute("BEGIN")
        await conn.execute("CREATE TABLE left_open (id int)")

    async with pool.acquire() as conn:
        assert not conn.is_in_transaction()
        assert await conn.fetchval("SELECT to_regclass('public.left_open')") is None
