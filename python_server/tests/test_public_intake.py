"""The public sign-up route: what a visitor can and cannot set."""

from __future__ import annotations

import pytest
from starlette.requests import Request

from python_server import main, models, routes


class _Db:
    async def execute_one(self, query, *args):
        return {"exists": 1}


@pytest.fixture
def created(monkeypatch):
    """Calls the route and returns what it handed to PNMService.create_pnm."""
    handed = {}

    async def create_pnm(pnm_data, chapter_id):
        handed["pnm"] = pnm_data
        handed["chapter_id"] = chapter_id
        return pnm_data

    monkeypatch.setattr(routes, "get_db", lambda: _Db())
    monkeypatch.setattr(routes.pnm_service, "create_pnm", create_pnm)
    monkeypatch.setattr(routes.limiter, "enabled", False)

    async def submit(**fields):
        request = Request({
            "type": "http", "method": "POST", "path": "/api/v1/public/chapters/c1/intake", "headers": [],
            "client": ("203.0.113.9", 1234), "query_string": b"", "app": main.app,
        })
        await routes.public_intake("c1", routes.PublicIntake(**fields), request, source=None)
        return handed["pnm"]

    return submit


@pytest.mark.parametrize("stage", [models.PNMStage.PNM, models.PNMStage.PROSPECT])
async def test_a_visitor_cannot_set_a_photo_link(created, stage):
    pnm = await created(
        name="Walk Up", email="walkup@test.local", stage=stage, photo_url="https://elsewhere.test/a.jpg"
    )

    assert pnm.photo_url is None
    # Everything the form does send still arrives.
    assert (pnm.name, pnm.email, pnm.stage) == ("Walk Up", "walkup@test.local", stage)


async def test_a_visitor_cannot_assign_an_owner_or_skip_the_funnel(created):
    pnm = await created(
        name="Walk Up", email="walkup@test.local",
        owner_user_id="00000000-0000-0000-0000-000000000001", stage=models.PNMStage.BID,
    )

    assert pnm.owner_user_id is None
    assert pnm.stage == models.PNMStage.PNM
