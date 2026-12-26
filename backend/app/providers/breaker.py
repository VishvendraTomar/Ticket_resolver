"""Break a step on purpose, to see what happens and that we can continue.

docs/failure-modes/evaluation.md #10-#14. Only in local and test: Settings refuses BREAK_FILE
elsewhere. Sits around the outside services, inside our own retries and checks.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Sequence
from dataclasses import replace
from enum import StrEnum
from pathlib import Path

from app.providers.embeddings.base import EmbeddingUnavailable, InputType, RawEmbedder
from app.providers.llm.base import LLM, LLMUnavailable, StructuredResult, T, Tier
from app.providers.parser.base import ParsedDocument, Parser
from app.providers.reranker.base import Reranker, RerankerError, Reranking

SLOW_SECONDS = 60.0
UNRELATED = "The canteen serves soup on Thursdays."


class Step(StrEnum):
    READ = "read"
    TAG = "tag"
    EMBED = "embed"
    TRANSLATE = "translate"
    SEARCH = "search"
    JUDGE = "judge"


class Mode(StrEnum):
    DOWN = "down"
    SLOW = "slow"
    CRASH = "crash"
    NONSENSE = "nonsense"  # well formed, but wrong: no step can notice


def broken(file: Path, step: Step) -> Mode | None:
    """Read at every call, so a step can be repaired while everything runs. No file: all is well."""
    try:
        lines = file.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    modes: dict[Step, Mode] = {}
    for line in lines:
        rule = line.split("#")[0].strip()
        if rule:
            name, _, mode = rule.partition("=")
            modes[Step(name.strip())] = Mode(mode.strip())  # a typing mistake is an error (#11)
    return modes.get(step)


async def _trip(file: Path, step: Step, outage: Exception) -> bool:
    """Do what the switch says. True: the caller must return nonsense."""
    mode = broken(file, step)
    if mode is Mode.DOWN:
        raise outage
    if mode is Mode.SLOW:
        await asyncio.sleep(SLOW_SECONDS)
    if mode is Mode.CRASH:
        os._exit(1)
    return mode is Mode.NONSENSE


class BreakableEmbedder:
    def __init__(self, real: RawEmbedder, file: Path) -> None:
        self.real, self.file = real, file
        self.model_key, self.dims = real.model_key, real.dims

    async def embed_one(self, text: str, input_type: InputType) -> list[float]:
        step = Step.SEARCH if input_type is InputType.QUERY else Step.EMBED
        if await _trip(self.file, step, EmbeddingUnavailable("switched off")):
            return [1.0] + [0.0] * (self.dims - 1)  # every text means the same
        return await self.real.embed_one(text, input_type)


class BreakableLLM:
    # By the shape of the answer. A new use of the model must be added here.
    STEPS = {"TagSuggestions": Step.TAG, "Translations": Step.TRANSLATE}  # noqa: RUF012

    def __init__(self, real: LLM, file: Path) -> None:
        self.real, self.file = real, file

    async def structured(
        self, *, system: str, user: str, schema: type[T], tier: Tier = Tier.SMALL
    ) -> StructuredResult[T]:
        step = self.STEPS[schema.__name__]
        nonsense = await _trip(self.file, step, LLMUnavailable("switched off"))
        result = await self.real.structured(system=system, user=user, schema=schema, tier=tier)
        if not nonsense:
            return result
        data = result.value.model_dump()
        if step is Step.TRANSLATE:
            data["translations"] = [{**t, "text": UNRELATED} for t in data["translations"]]
        else:
            data |= {"jurisdiction": "US-NY", "sections": []}  # a real place, the wrong one
        return replace(result, value=schema.model_validate(data))


class BreakableReranker:
    def __init__(self, real: Reranker, file: Path) -> None:
        self.real, self.file = real, file

    async def rerank(self, query: str, passages: Sequence[str]) -> Reranking:
        nonsense = await _trip(self.file, Step.JUDGE, RerankerError("switched off"))
        result = await self.real.rerank(query, passages)
        # "Nothing helps": the most dangerous wrong grade, it hides a rule that exists.
        return replace(result, scores=[0.0] * len(passages)) if nonsense else result


class BreakableParser:
    def __init__(self, real: Parser, file: Path) -> None:
        self.real, self.file = real, file
        self.name = real.name

    def parse(self, data: bytes, mime_type: str, file_name: str) -> ParsedDocument:
        mode = broken(self.file, Step.READ)
        if mode is Mode.DOWN:
            raise ConnectionError("switched off")
        if mode is Mode.SLOW:
            time.sleep(SLOW_SECONDS)
        if mode is Mode.CRASH:
            os._exit(1)
        parsed = self.real.parse(data, mime_type, file_name)
        if mode is Mode.NONSENSE:
            return replace(parsed, blocks=[replace(b, text=b.text[::-1]) for b in parsed.blocks])
        return parsed
