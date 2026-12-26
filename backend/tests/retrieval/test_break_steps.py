"""docs/failure-modes/evaluation.md #12, #13: break each step, repair it, continue."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.providers import breaker
from app.providers.embeddings.fake import FakeRawEmbedder
from app.providers.embeddings.validating import ValidatingEmbedder
from app.providers.parser.fake import FakeParser
from tests.conftest import World
from tests.knowledge import test_resume as documents
from tests.knowledge.helpers import rows
from tests.retrieval.test_questions import (
    QUESTION,
    Killed,
    Services,
    attempts,
    detail,
    kb,
    resume,
    send,
    services,
    time_is_up,
)  # fmt: skip
from tests.retrieval.test_retrieval import KB

__all__ = ["kb", "services"]  # fixtures
pytestmark = pytest.mark.db

ONCE = {step: ["done"] for step in ("filter", "translate", "search", "judge", "decide")}


async def no_wait(_: float) -> None: ...


def raise_killed(_: int) -> None:
    raise Killed


@pytest.fixture
def switches(tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The switches around the stand-ins, and `crash` that spares the test process."""
    file = tmp_path / "switches"
    raw = breaker.BreakableEmbedder(FakeRawEmbedder(services.embedder.dims), file)
    services.embedder.real = ValidatingEmbedder(raw, max_tokens=1800, sleep=no_wait)
    services.llm = breaker.BreakableLLM(services.llm, file)  # type: ignore[assignment]
    services.judge = breaker.BreakableReranker(services.judge, file)  # type: ignore[assignment]
    monkeypatch.setattr("app.providers.breaker.os._exit", raise_killed)
    return file


async def whole(kb: KB) -> dict[str, Any]:
    """The result of an unbroken run."""
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    out: dict[str, Any] = await kb.post("/retrieve", QUESTION)
    assert out["trace"]["reranked"]
    assert not out["trace"]["untranslated"]
    return out


def same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return {**a, "question_id": None} == {**b, "question_id": None}


@pytest.mark.parametrize("mode", ["down", "slow"])
async def test_search_pauses_and_continues(
    kb: KB, switches: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    expected = await whole(kb)
    monkeypatch.setattr("app.questions.service.EMBED_TIMEOUT_SECONDS", 0.2)
    switches.write_text(f"search={mode}")
    r = await send(kb, "POST", "/retrieve", QUESTION)
    assert (r.status_code, r.json()["error"]["code"]) == (503, "paused")
    qid = r.json()["error"]["details"]["question_id"]
    switches.write_text("")
    monkeypatch.undo()
    assert same(await resume(kb, qid), expected)
    assert await attempts(kb, qid) == ONCE | {"search": ["failed", "done"]}


@pytest.mark.parametrize("mode", ["down", "slow"])
@pytest.mark.parametrize("step", ["translate", "judge"])
async def test_optional_steps_are_skipped_and_marked(
    kb: KB, switches: Path, monkeypatch: pytest.MonkeyPatch, step: str, mode: str
) -> None:
    await whole(kb)
    monkeypatch.setattr("app.retrieval.translate.TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr("app.retrieval.service.JUDGE_TIMEOUT_SECONDS", 0.2)
    switches.write_text(f"{step}={mode}")
    out = await kb.post("/retrieve", QUESTION)
    assert out["status"] == "ok"
    assert out["trace"]["reranked"] is (step != "judge")
    assert out["trace"]["untranslated"] == (["en"] if step == "translate" else [])
    assert await attempts(kb, out["question_id"]) == ONCE | {step: ["degraded"]}


@pytest.mark.parametrize("step", ["translate", "search", "judge"])
async def test_crash_continues_at_that_step(
    kb: KB, switches: Path, app_engine: AsyncEngine, step: str
) -> None:
    expected = await whole(kb)
    switches.write_text(f"{step}=crash")
    with pytest.raises(BaseException):  # noqa: B017, PT011
        await send(kb, "POST", "/retrieve", QUESTION)
    switches.write_text("")
    qid = (await send(kb, "GET", "/questions?status=running")).json()[0]["id"]
    await time_is_up(app_engine, kb, qid)
    assert same(await resume(kb, qid), expected)
    assert await attempts(kb, qid) == ONCE | {step: ["interrupted", "done"]}


async def test_nonsense_raises_no_alarm(kb: KB, switches: Path) -> None:
    """Why the golden set is needed: every step says it went well."""
    await whole(kb)
    switches.write_text("judge=nonsense")
    out = await kb.post("/retrieve", QUESTION)
    assert out["status"] == "no_evidence"  # but there is a rule
    assert await attempts(kb, out["question_id"]) == ONCE
    assert (await detail(kb, out["question_id"]))["status"] == "done"


@pytest.mark.parametrize("mode", ["down", "crash"])
@pytest.mark.parametrize("step", ["read", "tag", "embed"])
async def test_document_steps(
    client: AsyncClient,
    world: World,
    app_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    mode: str,
) -> None:
    file = tmp_path / "switches"
    monkeypatch.setattr("app.providers.breaker.os._exit", raise_killed)
    parser: Any = breaker.BreakableParser(FakeParser(), file)
    llm: Any = breaker.BreakableLLM(documents.FakeLLM(), file)
    counting: Any = documents.CountingEmbedder()
    raw = breaker.BreakableEmbedder(FakeRawEmbedder(counting.dims), file)
    counting.real = ValidatingEmbedder(raw, max_tokens=1800, sleep=no_wait)

    async def work(vid: str) -> str:
        if step == "embed":
            return await documents.embed(world.ws_b, vid, counting)
        return await documents.ingest(world.ws_b, vid, parser=parser, llm=llm)

    make = documents.awaiting_embed if step == "embed" else documents.queued
    unbroken, vid = await make(client, world, app_engine), await make(client, world, app_engine)
    assert await work(unbroken) == "done"
    file.write_text(f"{step}={mode}")
    if (step, mode) == ("tag", "down"):  # suggestions are optional
        assert await work(vid) == "done"
        assert (await documents.attempts(client, world, vid))["tag"] == ["degraded"]
        return
    with pytest.raises(BaseException):  # noqa: B017, PT011
        await work(vid)
    file.write_text("")
    # The next attempt comes later: the worker's retry, or the check every minute.
    await documents.expire_lease(app_engine, world.ws_b, vid)
    assert await work(vid) == "done"

    first = "failed" if mode == "down" else "interrupted"
    expected = await documents.attempts(client, world, unbroken)
    assert await documents.attempts(client, world, vid) == expected | {step: [first, "done"]}
    stmt = """SELECT split_part(c.text, '<!--', 1), count(e.chunk_id) FROM chunks c
              LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id
              WHERE c.version_id = :v GROUP BY c.id, c.text ORDER BY 1"""
    results = [await rows(app_engine, world.ws_b, stmt, v=v) for v in (unbroken, vid)]
    assert results[0] == results[1]
