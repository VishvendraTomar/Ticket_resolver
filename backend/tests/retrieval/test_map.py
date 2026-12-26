"""docs/failure-modes/map.md"""

from __future__ import annotations

import json
from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import World
from tests.retrieval import test_questions as q
from tests.retrieval.test_questions import QUESTION, Services, detail, pause, resume, time_is_up
from tests.retrieval.test_retrieval import EMPLOYEE, KB

pytestmark = pytest.mark.db
services = q.services


@pytest.fixture
async def kb(client: AsyncClient, world: World) -> KB:
    kb = KB(client, world.bob, world.ws_b)
    field = {"key": "worker_type", "name": "Type", "allowed_values": ["employee", "contractor"]}
    await kb.post("/scope-fields", field, 201)
    return kb


async def get_map(kb: KB) -> dict[str, object]:
    r = await kb.client.get(f"/v1/workspaces/{kb.ws}/map", headers=kb.who.headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


async def test_cuts_end_at_what_the_filter_allows(kb: KB, services: Services) -> None:
    text = "Staff receive 30 days of annual leave."
    await kb.add("Germany", text, "DE")
    await kb.add("Germany, employees", text, "DE", scope=EMPLOYEE)
    await kb.add("Germany, later", text, "DE", effective_from=date(2090, 1, 1))
    await kb.add("Germany, over", text, "DE", effective_to=date(2026, 2, 1))
    await kb.add("Everyone", text, "GLOBAL")
    await kb.add("France", text, "FR")
    out = await kb.post("/retrieve", QUESTION)  # Germany, worker type unknown
    summary = (await detail(kb, out["question_id"]))["steps"][0]["summary"]
    assert summary["cuts"] == {"published": 6, "place": 5, "date": 3, "scope": 2}
    assert summary["chunks"] == out["trace"]["allowed_chunks"] == 2
    assert (await get_map(kb))["passages_by_place"] == {"DE": 4, "FR": 1, "GLOBAL": 1}


async def test_only_the_last_attempt_counts(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    qid = await pause(kb, services)
    assert (await get_map(kb))["questions"]["search"] == {"failed": 1}  # type: ignore[index]
    await resume(kb, qid)
    seen = await get_map(kb)
    assert seen["questions"]["search"] == {"done": 1}  # type: ignore[index]
    assert seen["documents"]["embed"] == {"done": 1}  # type: ignore[index]


async def test_dead_work_is_not_shown_as_running(
    kb: KB, services: Services, app_engine: AsyncEngine
) -> None:
    services.embedder.error = q.Killed()
    with pytest.raises(BaseException):  # noqa: B017, PT011
        await q.send(kb, "POST", "/retrieve", QUESTION)
    assert (await get_map(kb))["questions"]["search"] == {"running": 1}  # type: ignore[index]
    qid = (await q.send(kb, "GET", "/questions")).json()[0]["id"]
    await time_is_up(app_engine, kb, qid)
    assert (await get_map(kb))["questions"]["search"] == {"interrupted": 1}  # type: ignore[index]


async def test_waiting_for_a_person(kb: KB) -> None:
    from tests.knowledge.helpers import unique_md, upload

    await upload(kb.client, kb.who, kb.ws, unique_md("## 1. Leave\n\nText."), title="New")
    seen = await get_map(kb)
    assert (seen["waiting_for_review"], seen["waiting_for_publishing"]) == (1, 0)


async def test_map_holds_no_question_text(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    out = await kb.post("/retrieve", {**QUESTION, "query": "leave for Zyxwvut"})
    seen = json.dumps(await get_map(kb))
    assert "Zyxwvut" not in seen
    assert out["question_id"] not in seen
