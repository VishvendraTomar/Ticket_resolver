"""docs/failure-modes/runs.md #1: kill a real worker process, then continue."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.providers.parser.fake import FakeParser
from tests.conftest import World
from tests.knowledge.helpers import get_version
from tests.knowledge.test_resume import (
    BIG_POLICY,
    CountingEmbedder,
    attempts,
    awaiting_embed,
    embed,
    expire_lease,
    ingest,
    queued,
)

pytestmark = pytest.mark.db

BACKEND = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("stage", ["read", "tag", "embed"])
async def test_killed_process_continues(
    client: AsyncClient, world: World, app_engine: AsyncEngine, stage: str
) -> None:
    make = awaiting_embed if stage == "embed" else queued
    vid = await make(client, world, app_engine)
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "tests.knowledge.crash_child", stage, world.ws_b, vid, BIG_POLICY,
        cwd=BACKEND, stdout=asyncio.subprocess.PIPE,
    )  # fmt: skip
    assert child.stdout is not None
    try:
        line = await asyncio.wait_for(child.stdout.readline(), timeout=60)
    finally:
        child.kill()
        await child.wait()
    assert line.strip() == b"reached"
    version = await get_version(client, world.bob, world.ws_b, vid)
    assert version["pipeline_status"] == {"read": "parsing", "tag": "tagging"}.get(
        stage, "embedding"
    )
    await expire_lease(app_engine, world.ws_b, vid)

    if stage == "embed":
        embedder = CountingEmbedder()
        assert await embed(world.ws_b, vid, embedder) == "done"
        report = (await get_version(client, world.bob, world.ws_b, vid))["parse_report"]
        assert len(embedder.texts) == report["chunks"] - 64  # the first batch was kept
    else:
        parser = FakeParser()
        assert await ingest(world.ws_b, vid, parser=parser) == "done"
        assert parser.calls == (1 if stage == "read" else 0)
    done = await attempts(client, world, vid)
    assert done[stage] == ["interrupted", "done"]
    assert all(statuses == ["done"] for step, statuses in done.items() if step != stage)
