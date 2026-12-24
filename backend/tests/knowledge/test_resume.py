"""docs/failure-modes/runs.md: continue where it stopped. Real kills: test_crash.py."""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from kombu.exceptions import OperationalError as BrokerDown
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import get_sessionmaker
from app.ingestion import leases, pipeline
from app.providers.embeddings import get_embedder
from app.providers.embeddings.base import EmbeddingUnavailable, InputType
from app.providers.llm.base import LLMUnavailable
from app.providers.llm.fake import FakeLLM
from app.providers.parser.base import ParsedDocument
from app.providers.parser.fake import FakeParser
from app.providers.storage import get_storage
from tests.conftest import World
from tests.knowledge.helpers import confirm, get_version, rows, unique_md, upload
from workers import tasks

pytestmark = pytest.mark.db

# 150 sections make 150 chunks: three batches of embeddings (64 + 64 + 22).
BIG_POLICY = "# Handbook\n\n" + "\n\n".join(
    f"## {i}. Rule {i}\n\nRule number {i} applies to all staff of the company." for i in range(150)
)


class Killed(BaseException):
    """Like a killed process: no `except Exception` runs, so nothing is tidied up."""


class KillingParser(FakeParser):
    def parse(self, data: bytes, mime_type: str, file_name: str) -> ParsedDocument:
        raise Killed


class KillingLLM(FakeLLM):
    async def structured(self, **_: Any) -> Any:
        raise Killed


class CountingEmbedder:
    """The fake embedder; fails with `error` once it has embedded `limit` texts."""

    def __init__(self, limit: int | None = None, error: BaseException | None = None) -> None:
        self.real = get_embedder()
        self.model_key, self.dims = self.real.model_key, self.real.dims
        self.limit, self.error = limit, error
        self.texts: list[str] = []

    async def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        if self.limit is not None and len(self.texts) >= self.limit:
            assert self.error is not None
            raise self.error
        self.texts += texts
        return await self.real.embed(texts, input_type)


async def set_version(engine: AsyncEngine, ws: str, vid: str, **values: object) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in values)
    async with engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": ws})
        await conn.execute(
            text(f"UPDATE document_versions SET {sets} WHERE id = :v"),  # noqa: S608
            {"v": vid, **values},
        )


async def expire_lease(engine: AsyncEngine, ws: str, vid: str) -> None:
    """Two minutes later, without waiting."""
    await set_version(
        engine, ws, vid, pipeline_lease_until=datetime.now(UTC) - timedelta(seconds=1)
    )


@pytest.fixture
def no_jobs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Collect queued jobs instead of running them inline."""
    jobs: list[tuple[str, str]] = []
    for name in ("ingest", "embed"):
        monkeypatch.setattr(
            f"app.api.v1.knowledge.enqueue_{name}",
            lambda ws, vid, name=name: jobs.append((name, str(vid))),
        )
        monkeypatch.setattr(
            f"workers.tasks.enqueue_{name}",
            lambda ws, vid, name=name: jobs.append((name, str(vid))),
        )
    return jobs


async def _without_jobs(make: Any) -> Any:
    with pytest.MonkeyPatch.context() as mp:
        for name in ("ingest", "embed"):
            mp.setattr(f"app.api.v1.knowledge.enqueue_{name}", lambda ws, vid: None)
        return await make()


async def queued(client: AsyncClient, world: World, engine: AsyncEngine) -> str:
    """An uploaded document whose job hasn't run."""
    doc = await _without_jobs(lambda: upload(client, world.bob, world.ws_b, unique_md(BIG_POLICY)))
    return str(doc["versions"][0]["id"])


async def awaiting_embed(client: AsyncClient, world: World, engine: AsyncEngine) -> str:
    vid = await queued(client, world, engine)
    assert await ingest(world.ws_b, vid) == pipeline.DONE
    await _without_jobs(lambda: confirm(client, world.bob, world.ws_b, vid))
    return vid


async def ingest(
    ws: str, vid: str, *, parser: FakeParser | None = None, llm: FakeLLM | None = None
) -> str:
    return await pipeline.ingest_version(
        get_sessionmaker(),
        uuid.UUID(ws),
        uuid.UUID(vid),
        parser=parser or FakeParser(),
        storage=get_storage(),
        llm=llm or FakeLLM(),
    )


async def embed(ws: str, vid: str, embedder: CountingEmbedder) -> str:
    return await pipeline.embed_version(
        get_sessionmaker(),
        uuid.UUID(ws),
        uuid.UUID(vid),
        embedder=embedder,  # type: ignore[arg-type]
    )


async def steps(client: AsyncClient, world: World, vid: str) -> list[dict[str, Any]]:
    r = await client.get(
        f"/v1/workspaces/{world.ws_b}/versions/{vid}/steps", headers=world.bob.headers
    )
    assert r.status_code == 200, r.text
    found: list[dict[str, Any]] = r.json()
    return found


async def attempts(client: AsyncClient, world: World, vid: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for s in await steps(client, world, vid):
        out[s["step"]].append(s["status"])
    return dict(out)


async def status(client: AsyncClient, world: World, vid: str) -> str:
    version = await get_version(client, world.bob, world.ws_b, vid)
    return str(version["pipeline_status"])


async def test_steps_are_recorded(
    client: AsyncClient, world: World, app_engine: AsyncEngine
) -> None:
    vid = await awaiting_embed(client, world, app_engine)
    assert await embed(world.ws_b, vid, CountingEmbedder()) == pipeline.DONE
    found = await steps(client, world, vid)
    assert [(s["step"], s["status"]) for s in found] == [
        ("read", "done"), ("split", "done"), ("tag", "done"), ("embed", "done"),
    ]  # fmt: skip
    assert found[1]["summary"]["chunks"] == found[3]["summary"]["embedded"] == 150
    assert "output" not in found[0]
    # The saved blocks are dropped once nothing can need them.
    kept = "SELECT count(*) FROM run_steps WHERE output IS NOT NULL"
    assert await rows(app_engine, world.ws_b, kept) == [(0,)]


async def test_one_dropped_connection_heals_itself(
    client: AsyncClient, world: World, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await queued(client, world, app_engine)
    real, calls = get_storage(), []

    class Flaky:
        async def get(self, key: str) -> bytes:
            calls.append(key)
            if len(calls) == 1:
                raise ConnectionError("connection reset")
            return await real.get(key)

    monkeypatch.setattr("workers.tasks.get_storage", lambda: Flaky())
    assert tasks.ingest_version_task.apply(args=[world.ws_b, vid]).get() == pipeline.DONE
    assert await status(client, world, vid) == "awaiting_review"
    first = (await steps(client, world, vid))[0]
    assert (first["status"], first["error_kind"]) == ("failed", "temporary")
    assert (await attempts(client, world, vid))["read"] == ["failed", "done"]


async def test_continues_at_the_step_that_stopped(
    client: AsyncClient, world: World, app_engine: AsyncEngine
) -> None:
    vid = await queued(client, world, app_engine)
    parser = FakeParser()
    with pytest.raises(Killed):
        await ingest(world.ws_b, vid, parser=parser, llm=KillingLLM())
    sql = "SELECT id FROM sections WHERE version_id = :v ORDER BY ordinal"
    before = await rows(app_engine, world.ws_b, sql, v=vid)

    assert await ingest(world.ws_b, vid, parser=parser) == pipeline.SKIPPED  # still held
    await expire_lease(app_engine, world.ws_b, vid)
    assert await ingest(world.ws_b, vid, parser=parser) == pipeline.DONE
    assert parser.calls == 1
    assert await rows(app_engine, world.ws_b, sql, v=vid) == before
    assert await attempts(client, world, vid) == {
        "read": ["done"], "split": ["done"], "tag": ["interrupted", "done"],
    }  # fmt: skip


async def test_continuing_gives_the_same_result(
    client: AsyncClient, world: World, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Split from the saved blocks, not from the parser: nothing may be lost on the way."""
    whole, broken = [await queued(client, world, app_engine) for _ in range(2)]
    assert await ingest(world.ws_b, whole) == pipeline.DONE

    def kill(_: object) -> None:
        raise Killed

    with monkeypatch.context() as mp:
        mp.setattr("app.ingestion.pipeline.build_sections", kill)
        with pytest.raises(Killed):
            await ingest(world.ws_b, broken)
    await expire_lease(app_engine, world.ws_b, broken)
    parser = FakeParser()
    assert await ingest(world.ws_b, broken, parser=parser) == pipeline.DONE
    assert parser.calls == 0
    sql = "SELECT ordinal, heading_path, text, page_start FROM sections WHERE version_id = :v"
    sql += " ORDER BY ordinal"
    same = [await rows(app_engine, world.ws_b, sql, v=v) for v in (whole, broken)]
    # The upload helper ends each file with its own comment, so the last section differs.
    assert len(same[0]) == len(same[1]) == 150
    assert same[0][:-1] == same[1][:-1]


async def test_changed_input_runs_the_step_again(
    client: AsyncClient, world: World, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    class NewParser(FakeParser):
        name = "fake-markdown 2"

    for change in ("parser", "rules"):
        vid = await queued(client, world, app_engine)
        with pytest.raises(Killed):
            await ingest(world.ws_b, vid, llm=KillingLLM())
        await expire_lease(app_engine, world.ws_b, vid)
        parser = NewParser() if change == "parser" else FakeParser()
        with monkeypatch.context() as mp:
            if change == "rules":
                mp.setattr(pipeline, "SPLIT_RULES", pipeline.SPLIT_RULES + 1)
            assert await ingest(world.ws_b, vid, parser=parser) == pipeline.DONE
        done = await attempts(client, world, vid)
        assert len(done["read"]) == parser.calls + 1 == (2 if change == "parser" else 1)
        assert len(done["split"]) == 2


async def test_embedding_keeps_finished_batches(
    client: AsyncClient, world: World, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await awaiting_embed(client, world, app_engine)
    down = CountingEmbedder(128, EmbeddingUnavailable("503 from provider"))
    monkeypatch.setattr("workers.tasks.get_embedder", lambda: down)
    assert tasks.embed_version_task.apply(args=[world.ws_b, vid]).get() == "failed"
    assert await status(client, world, vid) == "failed"

    up = CountingEmbedder()
    monkeypatch.setattr("workers.tasks.get_embedder", lambda: up)
    r = await client.post(
        f"/v1/workspaces/{world.ws_b}/versions/{vid}/retry", headers=world.bob.headers
    )
    assert r.status_code == 200, r.text
    assert await status(client, world, vid) == "ready"
    assert len(down.texts) == 128
    assert len(up.texts) == 22  # not 150
    last = (await steps(client, world, vid))[-1]["summary"]
    assert (last["already_saved"], last["embedded"], last["chunks"]) == (128, 22, 150)


async def test_a_document_that_keeps_crashing_the_worker_is_stopped(
    client: AsyncClient, world: World, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await queued(client, world, app_engine)
    for _ in range(pipeline.MAX_CRASHES):
        with pytest.raises(Killed):
            await ingest(world.ws_b, vid, parser=KillingParser())
        await expire_lease(app_engine, world.ws_b, vid)
    parser = FakeParser()
    monkeypatch.setattr("workers.tasks.get_parser", lambda: parser)
    assert tasks.ingest_version_task.apply(args=[world.ws_b, vid]).get() == "failed"
    assert parser.calls == 0
    version = await get_version(client, world.bob, world.ws_b, vid)
    assert version["pipeline_status"] == "failed"
    assert "stopped 3 times" in version["pipeline_error"]
    # A person may decide to try again, and gets a fresh set of attempts.
    r = await client.post(
        f"/v1/workspaces/{world.ws_b}/versions/{vid}/retry", headers=world.bob.headers
    )
    assert r.status_code == 200, r.text
    assert await status(client, world, vid) == "awaiting_review"


@pytest.mark.parametrize("then", ["finishes", "fails"])
async def test_a_worker_that_lost_its_claim_changes_nothing(
    client: AsyncClient, world: World, app_engine: AsyncEngine, then: str
) -> None:
    vid = await awaiting_embed(client, world, app_engine)
    other = uuid.uuid4()

    class Slow(CountingEmbedder):
        async def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
            await set_version(app_engine, world.ws_b, vid, pipeline_run_id=other)
            if then == "fails":
                raise ValueError("a mistake of the first worker")
            return await super().embed(texts, input_type)

    with pytest.raises(pipeline.LeaseLost):
        await embed(world.ws_b, vid, Slow())
    version = await get_version(client, world.bob, world.ws_b, vid)
    assert (version["pipeline_status"], version["pipeline_error"]) == ("embedding", None)
    saved = await rows(
        app_engine,
        world.ws_b,
        "SELECT count(*) FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id "
        "WHERE c.version_id = :v",
        v=vid,
    )
    assert saved == [(0,)]


async def test_claim_is_renewed_while_working(
    client: AsyncClient, world: World, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await queued(client, world, app_engine)
    monkeypatch.setattr(leases, "HEARTBEAT_SECONDS", 0.05)
    sql = "SELECT pipeline_lease_until FROM document_versions WHERE id = :v"
    seen: list[datetime] = []

    class SlowLLM(FakeLLM):
        async def structured(self, **kwargs: Any) -> Any:
            if not seen:
                await expire_lease(app_engine, world.ws_b, vid)  # as if the step took minutes
                for _ in range(100):
                    until = (await rows(app_engine, world.ws_b, sql, v=vid))[0][0]
                    if until > datetime.now(UTC):
                        seen.append(until)
                        break
                    await asyncio.sleep(0.05)
            return await super().structured(**kwargs)

    assert await ingest(world.ws_b, vid, llm=SlowLLM()) == pipeline.DONE
    assert seen
    # And it stops with the job.
    await set_version(app_engine, world.ws_b, vid, pipeline_lease_until=None)
    await asyncio.sleep(0.2)
    assert await rows(app_engine, world.ws_b, sql, v=vid) == [(None,)]


async def test_abandoned_work_is_found_and_queued(
    client: AsyncClient, world: World, app_engine: AsyncEngine, no_jobs: list[tuple[str, str]]
) -> None:
    reading = await queued(client, world, app_engine)
    with pytest.raises(Killed):
        await ingest(world.ws_b, reading, parser=KillingParser())
    never_picked_up = await queued(client, world, app_engine)
    embedding = await awaiting_embed(client, world, app_engine)
    mine = {reading, never_picked_up, embedding}
    tasks.resume_stalled_task.apply().get()
    assert not mine & {vid for _, vid in no_jobs}  # all still within their time

    for vid in mine:
        await expire_lease(app_engine, world.ws_b, vid)
    tasks.resume_stalled_task.apply().get()
    assert {j for j in no_jobs if j[1] in mine} == {
        ("ingest", reading), ("ingest", never_picked_up), ("embed", embedding),
    }  # fmt: skip
    # The dead attempt isn't shown as running while the document waits for a worker.
    assert await attempts(client, world, reading) == {"read": ["interrupted"]}
    # Queued again, so it can be claimed at once.
    assert await ingest(world.ws_b, reading) == pipeline.DONE


async def test_waiting_work_is_left_alone(
    client: AsyncClient, world: World, app_engine: AsyncEngine, no_jobs: list[tuple[str, str]]
) -> None:
    vid = await queued(client, world, app_engine)
    ids = uuid.UUID(world.ws_b), uuid.UUID(vid)
    await pipeline.wait_for_retry(get_sessionmaker(), *ids, 80)  # a retry is planned
    tasks.resume_stalled_task.apply().get()
    assert ("ingest", vid) not in no_jobs
    await expire_lease(app_engine, world.ws_b, vid)
    for _ in range(3):
        tasks.resume_stalled_task.apply().get()
    assert no_jobs.count(("ingest", vid)) == 1  # not once a minute


async def test_queue_outage_does_not_fail_the_upload(
    client: AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(**_: object) -> None:
        raise BrokerDown("Error 111 connecting to redis")

    monkeypatch.setattr(tasks.ingest_version_task, "apply_async", down)
    doc = await upload(client, world.bob, world.ws_b)
    version = await get_version(client, world.bob, world.ws_b, doc["versions"][0]["id"])
    assert (version["pipeline_status"], version["stalled"]) == ("queued", False)


async def test_stalled_lookup_returns_ids_only(
    client: AsyncClient, world: World, app_engine: AsyncEngine
) -> None:
    """The one place that looks across workspaces (runs.md #10)."""
    vid = await queued(client, world, app_engine)
    await set_version(
        app_engine, world.ws_b, vid, pipeline_lease_until=datetime(2000, 1, 1, tzinfo=UTC)
    )
    async with app_engine.connect() as conn:  # no workspace set
        result = await conn.execute(text("SELECT * FROM app_stalled_versions(100000)"))
        assert list(result.keys()) == ["workspace_id", "version_id"]
        found = {(str(w), str(v)) for w, v in result.all()}
        assert len(found) <= 500
        hidden = await conn.execute(text("SELECT count(*) FROM document_versions"))
        assert hidden.scalar_one() == 0  # the table itself stays closed
    assert (world.ws_b, vid) in found


async def test_old_message_cannot_undo_confirmed_tags(
    client: AsyncClient, world: World, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await awaiting_embed(client, world, app_engine)
    monkeypatch.setattr(
        "workers.tasks.get_embedder", lambda: CountingEmbedder(0, ValueError("wrong setting"))
    )
    assert tasks.embed_version_task.apply(args=[world.ws_b, vid]).get() == "failed"
    assert await ingest(world.ws_b, vid) == pipeline.SKIPPED
    version = await get_version(client, world.bob, world.ws_b, vid)
    assert version["tags_confirmed_at"] is not None


async def test_retry_shows_the_dead_attempt_as_interrupted(
    client: AsyncClient, world: World, app_engine: AsyncEngine, no_jobs: list[tuple[str, str]]
) -> None:
    """While it waits for a worker, nothing is running."""
    vid = await queued(client, world, app_engine)
    with pytest.raises(Killed):
        await ingest(world.ws_b, vid, parser=KillingParser())
    await expire_lease(app_engine, world.ws_b, vid)
    url = f"/v1/workspaces/{world.ws_b}/versions/{vid}/retry"
    assert (await client.post(url, headers=world.bob.headers)).status_code == 200
    assert ("ingest", vid) in no_jobs
    assert await attempts(client, world, vid) == {"read": ["interrupted"]}


async def test_retry_button_works_on_stuck_documents(
    client: AsyncClient, world: World, app_engine: AsyncEngine
) -> None:
    vid = await queued(client, world, app_engine)
    with pytest.raises(Killed):
        await ingest(world.ws_b, vid, parser=KillingParser())
    url = f"/v1/workspaces/{world.ws_b}/versions/{vid}/retry"
    assert (await client.post(url, headers=world.bob.headers)).status_code == 409  # may be alive
    await expire_lease(app_engine, world.ws_b, vid)
    assert (await get_version(client, world.bob, world.ws_b, vid))["stalled"] is True
    assert (await client.post(url, headers=world.bob.headers)).status_code == 200
    assert await status(client, world, vid) == "awaiting_review"


async def test_no_suggestions_is_marked_degraded(
    client: AsyncClient, world: World, app_engine: AsyncEngine
) -> None:
    class Down(FakeLLM):
        async def structured(self, **_: Any) -> Any:
            raise LLMUnavailable("503")

    vid = await queued(client, world, app_engine)
    assert await ingest(world.ws_b, vid, llm=Down()) == pipeline.DONE
    assert (await attempts(client, world, vid))["tag"] == ["degraded"]
    assert await status(client, world, vid) == "awaiting_review"
