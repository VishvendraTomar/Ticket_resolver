"""docs/failure-modes/evaluation.md #1, #5: at which stage a rule disappeared."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import get_sessionmaker, set_context
from app.evaluation.journey import Lost, lost_at, saved_outcome
from app.knowledge.models import Chunk
from app.providers.reranker import get_reranker
from app.providers.reranker.fake import FakeReranker
from tests.conftest import World
from tests.retrieval.test_retrieval import KB

pytestmark = pytest.mark.db

ASK = "How many days of annual leave?"


@pytest.fixture
def kb(client: AsyncClient, world: World) -> KB:
    return KB(client, world.bob, world.ws_b)


async def lost(kb: KB, quote: str, answer: dict[str, Any]) -> Lost | None:
    workspace = uuid.UUID(kb.ws)
    async with get_sessionmaker()() as session, session.begin():
        await set_context(session, workspace_id=workspace)
        stating = set(await session.scalars(select(Chunk.id).where(Chunk.text.contains(quote))))
        outcome = await saved_outcome(session, uuid.UUID(answer["question_id"]))
        assert outcome is not None
        return await lost_at(session, workspace, outcome, stating)


async def test_shown_and_not_written(kb: KB) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    out = await kb.ask(ASK, country="DE")
    assert await lost(kb, "30 days", out) is None
    assert await lost(kb, "31 days", out) is Lost.NOT_WRITTEN


async def test_filter(kb: KB) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    out = await kb.ask(ASK, country="FR")
    assert await lost(kb, "30 days", out) is Lost.NOT_APPLICABLE


async def test_override(kb: KB) -> None:
    _, general = await kb.add("Global", "Employees receive 25 days of annual leave.", "GLOBAL")
    await kb.add("Leave", "Employees receive 30 days of leave.", "DE", supersedes=[general])
    out = await kb.ask(ASK, country="DE")
    assert await lost(kb, "25 days", out) is Lost.REPLACED
    assert await lost(kb, "30 days", out) is None


async def test_search(kb: KB, monkeypatch: pytest.MonkeyPatch) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    await kb.add("Parking", "Bring your badge.", "DE")
    monkeypatch.setattr("app.retrieval.repo.CANDIDATES", 1)
    out = await kb.ask(ASK, country="DE")
    assert await lost(kb, "Bring your badge", out) is Lost.NOT_FOUND


async def test_judge(kb: KB) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    overrides = kb.client._transport.app.dependency_overrides  # type: ignore[attr-defined]
    overrides[get_reranker] = lambda: FakeReranker(lambda _q, _p: 0.0)
    try:
        out = await kb.ask(ASK, country="DE")
    finally:
        overrides.pop(get_reranker)
    assert out["status"] == "no_evidence"
    assert await lost(kb, "30 days", out) is Lost.JUDGED_AWAY


async def test_ranked_too_low_to_be_judged(kb: KB, monkeypatch: pytest.MonkeyPatch) -> None:
    """The judge never saw it, so it isn't the judge's fault."""
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    await kb.add("Parking", "Bring your badge.", "DE")
    monkeypatch.setattr("app.retrieval.service.RERANK_TOP", 1)
    overrides = kb.client._transport.app.dependency_overrides  # type: ignore[attr-defined]
    overrides[get_reranker] = lambda: FakeReranker()
    try:
        out = await kb.ask(ASK, country="DE")
    finally:
        overrides.pop(get_reranker)
    assert await lost(kb, "Bring your badge", out) is Lost.NOT_FOUND


async def test_below_the_limit(kb: KB) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    await kb.add("Parking", "Bring your badge.", "DE")
    out = await kb.ask(ASK, country="DE", limit=1)
    assert await lost(kb, "Bring your badge", out) is Lost.CUT_OFF


async def test_shown_through_a_reference(kb: KB) -> None:
    body = "## 1. Leave\n\nCarry over days as set out in Annex A.\n\n## Annex A\n\nFive days lapse."
    await kb.add("Leave", body, "DE")
    out = await kb.ask("carry over", country="DE", limit=1)
    assert "Five days" not in out["hits"][0]["text"]
    assert await lost(kb, "Five days lapse", out) is None
