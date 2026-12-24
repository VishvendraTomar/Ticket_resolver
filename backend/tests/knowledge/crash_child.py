"""A worker process that stops responding at one step, so test_crash.py can kill it."""

from __future__ import annotations

import asyncio
import sys
import time
import uuid
from typing import Any, NoReturn

from app.core.db import get_sessionmaker
from app.ingestion import pipeline
from app.providers.embeddings import get_embedder
from app.providers.embeddings.base import InputType
from app.providers.llm.fake import FakeLLM
from app.providers.parser.base import ParsedDocument
from app.providers.parser.fake import FakeParser


def hang() -> NoReturn:
    print("reached", flush=True)
    time.sleep(120)
    raise SystemExit("nobody killed me")


class Storage:
    async def get(self, key: str) -> bytes:
        return sys.argv[4].encode()


class HangingParser(FakeParser):
    def parse(self, data: bytes, mime_type: str, file_name: str) -> ParsedDocument:
        hang()


class HangingLLM(FakeLLM):
    async def structured(self, **_: Any) -> Any:
        hang()


class HangingEmbedder:
    """Saves one batch, then hangs in the second."""

    def __init__(self) -> None:
        self.real = get_embedder()
        self.model_key, self.dims, self.calls = self.real.model_key, self.real.dims, 0

    async def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        self.calls += 1
        if self.calls > 1:
            hang()
        return await self.real.embed(texts, input_type)


async def main(stage: str, ws: uuid.UUID, version: uuid.UUID) -> None:
    sm = get_sessionmaker()
    if stage == "embed":
        await pipeline.embed_version(sm, ws, version, embedder=HangingEmbedder())  # type: ignore[arg-type]
    else:
        await pipeline.ingest_version(
            sm,
            ws,
            version,
            parser=HangingParser() if stage == "read" else FakeParser(),
            storage=Storage(),  # type: ignore[arg-type]
            llm=HangingLLM() if stage == "tag" else FakeLLM(),
        )


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], uuid.UUID(sys.argv[2]), uuid.UUID(sys.argv[3])))
