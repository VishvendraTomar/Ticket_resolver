"""docs/failure-modes/runs.md #14-#26: questions continue after a failure."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import get_sessionmaker
from app.providers.embeddings import get_embedder
from app.providers.embeddings.base import EmbeddingUnavailable, InputType
from app.providers.llm import get_llm
from app.providers.llm.base import LLMUnavailable, StructuredResult
from app.providers.llm.fake import FakeLLM
from app.providers.reranker import get_reranker
from app.providers.reranker.fake import FakeReranker
from app.questions import service as questions
from app.retrieval.translate import Translation, Translations
from tests.conftest import World, add_member, new_person, sign_in
from tests.knowledge.helpers import rows
from tests.retrieval.test_retrieval import KB
from workers import tasks

pytestmark = pytest.mark.db

QUESTION = {"query": "How many days of annual leave?", "requester": {"country": "DE"}}


class Killed(BaseException):
    """Like a killed process: nothing is tidied up."""


class Embedder:
    """The fake embedder, failing with `error` while it is set."""

    def __init__(self) -> None:
        self.real = get_embedder()
        self.model_key, self.dims = self.real.model_key, self.real.dims
        self.error: BaseException | None = None
        self.calls = 0

    async def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return await self.real.embed(texts, input_type)


class CountingLLM(FakeLLM):
    def __init__(self) -> None:
        super().__init__()
        self.asked, self.down = 0, False

    async def structured(self, **kwargs: Any) -> Any:
        self.asked += 1
        if self.down:
            raise LLMUnavailable("503")
        data = json.loads(kwargs["user"])
        same = [Translation(language=c, text=data["question"]) for c in data["languages"]]
        value = Translations(question_language="en", translations=same)
        return StructuredResult(value=value, model="fake/translator")


class Services:
    """What the API and the worker use, so tests can break and repair it."""

    def __init__(self) -> None:
        self.embedder, self.llm, self.judge = Embedder(), CountingLLM(), FakeReranker()

    @property
    def tools(self) -> questions.Tools:
        return questions.Tools(self.embedder, self.llm, self.judge)  # type: ignore[arg-type]


@pytest.fixture
def kb(client: AsyncClient, world: World) -> KB:
    return KB(client, world.bob, world.ws_b)


@pytest.fixture
def services(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[Services]:
    s = Services()
    overrides = client._transport.app.dependency_overrides  # type: ignore[attr-defined]
    overrides[get_embedder] = lambda: s.embedder
    overrides[get_llm] = lambda: s.llm
    overrides[get_reranker] = lambda: s.judge
    monkeypatch.setattr("workers.tasks.get_llm", lambda: s.llm)
    monkeypatch.setattr("workers.tasks.get_reranker", lambda: s.judge)
    yield s
    for provider in (get_embedder, get_llm, get_reranker):
        overrides.pop(provider, None)


async def send(kb: KB, method: str, path: str, body: Any = None) -> Response:
    return await kb.client.request(
        method, f"/v1/workspaces/{kb.ws}{path}", json=body, headers=kb.who.headers
    )


async def pause(kb: KB, services: Services, question: dict[str, Any] = QUESTION) -> str:
    """Ask while embeddings are down; they work again afterwards."""
    services.embedder.error = EmbeddingUnavailable("503 from provider")
    r = await send(kb, "POST", "/retrieve", question)
    services.embedder.error = None
    assert r.status_code == 503, r.text
    return str(r.json()["error"]["details"]["question_id"])


async def resume(kb: KB, qid: str, expect: int = 200) -> Any:
    r = await send(kb, "POST", f"/questions/{qid}/continue")
    assert r.status_code == expect, r.text
    return r.json()


async def detail(kb: KB, qid: str) -> Any:
    r = await send(kb, "GET", f"/questions/{qid}")
    assert r.status_code == 200, r.text
    return r.json()


async def attempts(kb: KB, qid: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for s in (await detail(kb, qid))["steps"]:
        out[s["step"]].append(s["status"])
    return dict(out)


async def set_question(engine: AsyncEngine, kb: KB, qid: str, **values: object) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in values)
    async with engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": kb.ws})
        await conn.execute(
            text(f"UPDATE questions SET {sets} WHERE id = :q"),  # noqa: S608
            {"q": qid, **values},
        )


async def time_is_up(engine: AsyncEngine, kb: KB, qid: str) -> None:
    await set_question(engine, kb, qid, lease_until=datetime.now(UTC) - timedelta(seconds=1))


async def by_itself(kb: KB, qid: str, services: Services) -> str:
    return await questions.continue_by_itself(
        get_sessionmaker(), uuid.UUID(kb.ws), uuid.UUID(qid), services.tools
    )


async def test_a_question_is_kept_with_its_steps(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    out = await kb.post("/retrieve", QUESTION)
    assert out["status"] == "ok"
    seen = await detail(kb, out["question_id"])
    assert (seen["status"], seen["tries"], seen["input"]["query"]) == (
        "done", 1, QUESTION["query"],
    )  # fmt: skip
    assert [(s["step"], s["status"]) for s in seen["steps"]] == [
        ("filter", "done"), ("translate", "done"), ("search", "done"),
        ("judge", "done"), ("decide", "done"),
    ]  # fmt: skip
    listed = (await send(kb, "GET", "/questions?status=done")).json()
    assert [q["id"] for q in listed] == [out["question_id"]]
    assert (await send(kb, "GET", "/questions?status=paused")).json() == []


async def test_refused_questions_are_not_kept(kb: KB, services: Services) -> None:
    await kb.post("/retrieve", {"query": "x", "requester": {"country": "XX"}}, expect=422)
    assert (await send(kb, "GET", "/questions")).json() == []


async def test_outage_pauses_the_question(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    services.embedder.error = EmbeddingUnavailable("503 from provider")
    r = await send(kb, "POST", "/retrieve", QUESTION)
    assert (r.status_code, r.json()["error"]["code"]) == (503, "paused")
    assert r.headers["retry-after"]
    assert "hits" not in r.json()
    seen = await detail(kb, r.json()["error"]["details"]["question_id"])
    assert (seen["status"], seen["result"]) == ("paused", None)
    last = seen["steps"][-1]
    assert (last["step"], last["status"], last["error_kind"]) == ("search", "failed", "temporary")


async def test_a_bug_is_not_retried_but_the_question_is_kept(kb: KB, services: Services) -> None:
    services.embedder.error = ValueError("a mistake of ours")
    r = await send(kb, "POST", "/retrieve", QUESTION)
    assert (r.status_code, r.json()["error"]["code"]) == (500, "question_failed")
    assert "mistake" not in r.text
    qid = r.json()["error"]["details"]["question_id"]
    assert (await detail(kb, qid))["status"] == "failed"
    services.embedder.error = None  # fixed
    assert (await resume(kb, qid))["question_id"] == qid


async def test_continues_at_the_step_that_stopped(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    whole = await kb.post("/retrieve", QUESTION)
    before = services.llm.asked
    qid = await pause(kb, services)
    out = await resume(kb, qid)
    assert services.llm.asked == before + 1  # not translated twice
    assert await attempts(kb, qid) == {
        "filter": ["done"], "translate": ["done"], "search": ["failed", "done"],
        "judge": ["done"], "decide": ["done"],
    }  # fmt: skip
    # The same answer as without the outage.
    assert {**out, "question_id": None} == {**whole, "question_id": None}


async def test_a_judged_question_is_not_judged_twice(
    kb: KB, services: Services, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")

    async def kill(*_: object) -> None:
        raise Killed

    with monkeypatch.context() as mp:
        mp.setattr("app.retrieval.service.decide", kill)
        with pytest.raises(BaseException):  # noqa: B017, PT011
            await send(kb, "POST", "/retrieve", QUESTION)
    qid = (await send(kb, "GET", "/questions")).json()[0]["id"]
    embedded, judged = services.embedder.calls, len(services.judge.calls)
    await time_is_up(app_engine, kb, qid)
    assert (await resume(kb, qid))["status"] == "ok"
    assert (services.embedder.calls, len(services.judge.calls)) == (embedded, judged) == (1, 1)


@pytest.mark.parametrize("change", ["new version", "end", "withdraw", "override", "glossary"])
async def test_changed_policy_is_searched_again(
    kb: KB,
    services: Services,
    app_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    doc, vid = await kb.add("Leave", "Employees receive 24 days of annual leave.", "DE")

    async def kill(*_: object) -> None:
        raise Killed

    with monkeypatch.context() as mp:  # stop after the search is saved
        mp.setattr("app.retrieval.service.judge", kill)
        with pytest.raises(BaseException):  # noqa: B017, PT011
            await send(kb, "POST", "/retrieve", QUESTION)
    qid = (await send(kb, "GET", "/questions")).json()[0]["id"]
    await time_is_up(app_engine, kb, qid)

    if change == "new version":
        await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE", document=doc,
                     effective_from=date(2026, 6, 1))  # fmt: skip
    elif change == "end":
        await kb.post(f"/versions/{vid}/end", {"effective_to": "2026-06-01"})
    elif change == "withdraw":
        await kb.post(f"/versions/{vid}/withdraw", {"reason": "a mistake"})
    elif change == "override":
        await kb.add("Better leave", "Staff receive 35 days of annual leave.", "DE",
                     supersedes=[vid])  # fmt: skip
    else:
        await kb.post("/glossary", {"term": "annual leave", "synonyms": ["holiday"]}, expect=201)
    out = await resume(kb, qid)
    texts = " ".join(h["text"] for h in out["hits"])
    assert len((await attempts(kb, qid))["search"]) == 2
    if change == "new version":
        assert "30 days" in texts
    if change == "override":
        assert "35 days" in texts
    if change != "glossary":
        assert "24 days" not in texts


async def test_change_elsewhere_keeps_the_result(
    kb: KB, services: Services, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")

    async def kill(*_: object) -> None:
        raise Killed

    with monkeypatch.context() as mp:
        mp.setattr("app.retrieval.service.judge", kill)
        with pytest.raises(BaseException):  # noqa: B017, PT011
            await send(kb, "POST", "/retrieve", QUESTION)
    qid = (await send(kb, "GET", "/questions")).json()[0]["id"]
    await time_is_up(app_engine, kb, qid)
    await kb.add("Congés", "Employees receive 25 days of annual leave.", "FR")
    await resume(kb, qid)
    done = await attempts(kb, qid)
    assert (done["filter"], done["search"]) == (["done"], ["done"])


async def test_today_is_the_day_it_was_asked(
    kb: KB, services: Services, app_engine: AsyncEngine
) -> None:
    doc, _ = await kb.add("Leave", "Employees receive 24 days of annual leave.", "DE",
                          effective_from=date(2025, 1, 1))  # fmt: skip
    today = datetime.now(UTC).date()
    qid = await pause(kb, services)
    await set_question(app_engine, kb, qid, asked_on=today - timedelta(days=1))  # asked yesterday
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE", document=doc,
                 effective_from=today)  # fmt: skip
    out = await resume(kb, qid)
    assert out["context"]["event_date"] == str(today - timedelta(days=1))
    assert out["context"]["event_date_source"] == "default"
    assert "24 days" in out["hits"][0]["text"]


async def test_continue_twice_at_once(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    qid = await pause(kb, services)
    both = await asyncio.gather(*(send(kb, "POST", f"/questions/{qid}/continue") for _ in range(2)))
    codes = sorted(r.status_code for r in both)
    # The second is refused, or, if the first was quick, gets the finished result.
    assert codes in ([200, 409], [200, 200])
    assert (await attempts(kb, qid))["search"] == ["failed", "done"]


async def test_a_held_question_is_refused(
    kb: KB, services: Services, app_engine: AsyncEngine
) -> None:
    qid = await pause(kb, services)
    later = datetime.now(UTC) + timedelta(minutes=1)
    await set_question(
        app_engine, kb, qid, status="running", held_by=uuid.uuid4(), lease_until=later
    )
    await resume(kb, qid, expect=409)
    assert await by_itself(kb, qid, services) == "running"
    assert (await attempts(kb, qid))["search"] == ["failed"]


async def test_continuing_a_finished_question_returns_it(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    first = await kb.post("/retrieve", QUESTION)
    calls = services.embedder.calls
    assert await resume(kb, first["question_id"]) == first
    assert services.embedder.calls == calls


async def test_finished_question_shows_what_was_found(kb: KB, services: Services) -> None:
    _, vid = await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    first = await kb.post("/retrieve", QUESTION)
    await kb.post(f"/versions/{vid}/withdraw", {"reason": "a mistake"})
    assert (await detail(kb, first["question_id"]))["result"] == first
    assert (await kb.post("/retrieve", QUESTION))["status"] == "no_evidence"


async def test_abandoned_question_is_continued(
    kb: KB, services: Services, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    services.embedder.error = Killed()
    with pytest.raises(BaseException):  # noqa: B017, PT011
        await send(kb, "POST", "/retrieve", QUESTION)
    services.embedder.error = None
    qid = (await send(kb, "GET", "/questions")).json()[0]["id"]
    monkeypatch.setattr("workers.tasks.get_embedder", lambda: services.embedder)
    monkeypatch.setattr("workers.tasks.pipeline.claim_stalled", _nothing)

    tasks.resume_stalled_task.apply().get()
    assert (await detail(kb, qid))["status"] == "running"  # may still be alive
    await time_is_up(app_engine, kb, qid)
    tasks.resume_stalled_task.apply().get()
    seen = await detail(kb, qid)
    assert (seen["status"], seen["result"]["status"]) == ("done", "ok")
    assert (await attempts(kb, qid))["search"] == ["interrupted", "done"]


async def _nothing(_: object) -> list[object]:
    return []


async def test_gives_up_after_enough_tries(
    kb: KB, services: Services, app_engine: AsyncEngine
) -> None:
    qid = await pause(kb, services)
    services.embedder.error = EmbeddingUnavailable("still down")
    waits = []
    for expected in ["paused"] * (questions.MAX_TRIES - 2) + ["failed"]:
        sql = "SELECT lease_until - now() FROM questions WHERE id = :q"
        waits.append((await rows(app_engine, kb.ws, sql, q=qid))[0][0].total_seconds())
        await time_is_up(app_engine, kb, qid)
        assert await by_itself(kb, qid, services) == expected
    assert [round(w / 60) for w in waits] == [1, 2, 4, 8, 16]
    seen = await detail(kb, qid)
    assert "after 6 tries" in seen["error"]
    assert await by_itself(kb, qid, services) == "failed"  # left alone from now on
    services.embedder.error = None
    assert (await resume(kb, qid))["question_id"] == qid


async def test_a_question_that_keeps_crashing_is_stopped(
    kb: KB, services: Services, app_engine: AsyncEngine
) -> None:
    qid = await pause(kb, services)
    services.embedder.error = Killed()
    for _ in range(questions.MAX_TRIES - 1):
        await time_is_up(app_engine, kb, qid)
        with pytest.raises(Killed):
            await by_itself(kb, qid, services)
    await time_is_up(app_engine, kb, qid)
    assert await by_itself(kb, qid, services) == "failed"
    assert (await attempts(kb, qid))["search"][-1] == "interrupted"


async def test_losing_the_claim_discards_the_work(
    kb: KB, services: Services, app_engine: AsyncEngine
) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    qid = await pause(kb, services)
    other = uuid.uuid4()

    class Slow(Embedder):
        async def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
            await set_question(app_engine, kb, qid, held_by=other)
            return await super().embed(texts, input_type)

    services.embedder = Slow()
    await resume(kb, qid, expect=409)
    sql = "SELECT status, held_by FROM questions WHERE id = :q"
    assert await rows(app_engine, kb.ws, sql, q=qid) == [("running", other)]


async def test_slow_embeddings_pause(
    kb: KB, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Slow(Embedder):
        async def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
            await asyncio.sleep(30)
            raise AssertionError

    services.embedder = Slow()
    monkeypatch.setattr(questions, "EMBED_TIMEOUT_SECONDS", 0.05)
    r = await send(kb, "POST", "/retrieve", QUESTION)
    assert (r.status_code, r.json()["error"]["code"]) == (503, "paused")


async def test_degraded_steps_are_tried_again(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    services.llm.down = True
    qid = await pause(kb, services)
    services.llm.down = False
    out = await resume(kb, qid)
    assert (await attempts(kb, qid))["translate"] == ["degraded", "done"]
    assert out["trace"]["untranslated"] == []


async def test_judge_outage_is_marked_degraded(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    services.judge.down = True
    out = await kb.post("/retrieve", QUESTION)
    assert (out["status"], out["trace"]["reranked"]) == ("ok", False)
    assert (await attempts(kb, out["question_id"]))["judge"] == ["degraded"]


async def test_old_questions_are_forgotten(
    kb: KB, services: Services, app_engine: AsyncEngine
) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    old = (await kb.post("/retrieve", QUESTION))["question_id"]
    recent = (await kb.post("/retrieve", QUESTION))["question_id"]
    asked = datetime.now(UTC) - timedelta(days=900)
    for qid, days in ((old, 366), (recent, 364)):
        finished = datetime.now(UTC) - timedelta(days=days)
        # Asked long ago, finished later: only the second date counts.
        await set_question(app_engine, kb, qid, created_at=asked, finished_at=finished)
    assert tasks.forget_questions_task.apply().get() >= 1
    seen = await detail(kb, old)
    assert (seen["status"], seen["input"], seen["result"]) == ("done", None, None)
    assert seen["steps"]  # what happened, without what was said
    await resume(kb, old, expect=409)
    assert (await detail(kb, recent))["result"]["status"] == "ok"
    left = "SELECT count(*) FROM run_steps s JOIN runs r ON r.id = s.run_id WHERE s.output"
    left += " IS NOT NULL AND r.question_id = :a"
    assert await rows(app_engine, kb.ws, left, a=old) == [(0,)]


@pytest.mark.parametrize("status", ["paused", "running", "failed"])
async def test_unresolved_questions_are_never_forgotten(
    kb: KB, services: Services, app_engine: AsyncEngine, status: str
) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    qid = await pause(kb, services)
    ages = datetime.now(UTC) - timedelta(days=3000)
    await set_question(
        app_engine, kb, qid,
        status=status, created_at=ages, finished_at=ages if status == "failed" else None,
    )  # fmt: skip
    tasks.forget_questions_task.apply().get()
    seen = await detail(kb, qid)
    assert (seen["status"], seen["input"]["query"]) == (status, QUESTION["query"])
    with pytest.raises(IntegrityError):  # the database refuses it too
        await set_question(app_engine, kb, qid, input=None)
    assert (await resume(kb, qid))["status"] == "ok"


@pytest.mark.parametrize("role", ["policy_editor", "viewer", "integrator"])
async def test_questions_are_private(
    kb: KB, services: Services, client: AsyncClient, world: World, role: str
) -> None:
    """Whoever asked, and those who handle questions. Nobody else in the company."""
    theirs = (await kb.post("/retrieve", QUESTION))["question_id"]
    dave = new_person("dave")
    await sign_in(client, dave)
    await add_member(client, world.bob, kb.ws, dave, role)
    as_dave, as_carol = KB(client, dave, kb.ws), KB(client, world.carol, kb.ws)

    assert (await send(as_dave, "GET", "/questions")).json() == []
    assert (await send(as_dave, "GET", f"/questions/{theirs}")).status_code == 404
    await resume(as_dave, theirs, expect=404)

    own = (await as_dave.post("/retrieve", QUESTION))["question_id"]
    assert [q["id"] for q in (await send(as_dave, "GET", "/questions")).json()] == [own]
    assert (await detail(as_dave, own))["status"] == "done"
    await resume(as_dave, own)

    for handler in (kb, as_carol):  # an owner and an agent
        seen = {q["id"] for q in (await send(handler, "GET", "/questions")).json()}
        assert seen == {theirs, own}
        await resume(handler, own)


async def test_logbook_summaries_hold_no_question_text(kb: KB, services: Services) -> None:
    await kb.add("Leave", "Employees receive 30 days of annual leave.", "DE")
    secret = {"query": "leave for Zyxwvut", "requester": {"country": "DE"}}

    class Chatty(Exception):
        """Some libraries repeat the input in their messages."""

    services.embedder.error = Chatty("could not embed: leave for Zyxwvut")
    r = await send(kb, "POST", "/retrieve", secret)
    services.embedder.error = None
    assert "Zyxwvut" not in r.text
    qid = r.json()["error"]["details"]["question_id"]
    await resume(kb, qid)
    seen = await detail(kb, qid)
    assert "Zyxwvut" in seen["input"]["query"]
    assert "Zyxwvut" not in json.dumps([seen["steps"], seen["error"]])


async def test_lookups_return_ids_only(kb: KB, services: Services, app_engine: AsyncEngine) -> None:
    stalled = await pause(kb, services)
    old = (await kb.post("/retrieve", QUESTION))["question_id"]
    long_ago = datetime(2000, 1, 1, tzinfo=UTC)
    await set_question(app_engine, kb, stalled, lease_until=long_ago)
    await set_question(app_engine, kb, old, finished_at=long_ago)
    async with app_engine.connect() as conn:  # no workspace set
        for call, qid in (
            ("app_stalled_questions(500)", stalled),
            ("app_expired_questions('2001-01-01', 500)", old),
        ):
            result = await conn.execute(text(f"SELECT * FROM {call}"))  # noqa: S608
            assert list(result.keys()) == ["workspace_id", "question_id"]
            assert (kb.ws, qid) in {(str(w), str(q)) for w, q in result.all()}
        hidden = await conn.execute(text("SELECT count(*) FROM questions"))
        assert hidden.scalar_one() == 0


async def test_database_outage_is_a_clear_answer(
    kb: KB, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    def down(*_: object, **__: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr("app.retrieval.service.load_tree", down)
    r = await send(kb, "POST", "/retrieve", QUESTION)
    assert (r.status_code, r.json()["error"]["code"]) == (503, "unavailable")
