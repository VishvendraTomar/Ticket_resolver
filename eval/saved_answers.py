"""Paid model answers, kept on disk: asking the same again is free, and new calls need --paid.

docs/failure-modes/evaluation.md #16. The file is git-ignored (data/).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.providers.embeddings.base import Embedder, InputType
from app.providers.llm.base import LLM, StructuredResult, Tier
from app.providers.reranker.base import Reranker, Reranking


class NotPaidFor(RuntimeError):
    """This answer isn't saved, and nobody allowed a new call."""


class SavedAnswers:
    def __init__(self, file: Path, *, paid: bool) -> None:
        self.file, self.paid = file, paid
        self.calls: Counter[str] = Counter()  # new, paid ones
        self.data: dict[str, Any] = {}
        if file.exists():
            for line in file.read_text(encoding="utf-8").splitlines():
                key, value = json.loads(line)
                self.data[key] = value

    def key(self, *parts: object) -> str:
        text = json.dumps(parts, ensure_ascii=False, default=str)
        return hashlib.sha256(text.encode()).hexdigest()

    def allow(self, what: str) -> None:
        if not self.paid:
            raise NotPaidFor(f"{what}: not saved yet. A new call costs money: add --paid")
        self.calls[what] += 1

    def save(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.file.open("a", encoding="utf-8") as f:  # at once: a stopped run loses nothing
            f.write(json.dumps([key, value], ensure_ascii=False) + "\n")


class SavingEmbedder:
    def __init__(self, real: Embedder, saved: SavedAnswers) -> None:
        self.real, self.saved = real, saved
        self.model_key, self.dims = real.model_key, real.dims

    async def embed(self, texts: Sequence[str], input_type: InputType) -> list[list[float]]:
        keys = [self.saved.key(self.model_key, input_type, t) for t in texts]
        new = {k: t for k, t in zip(keys, texts, strict=True) if k not in self.saved.data}
        for _ in new:
            self.saved.allow("embedding")
        if new:
            vectors = await self.real.embed(list(new.values()), input_type)
            for key, vector in zip(new, vectors, strict=True):
                self.saved.save(key, vector)
        return [self.saved.data[k] for k in keys]


class SavingLLM:
    def __init__(self, real: LLM, saved: SavedAnswers, model: str) -> None:
        self.real, self.saved, self.model = real, saved, model

    async def structured(
        self, *, system: str, user: str, schema: type[Any], tier: Tier = Tier.SMALL
    ) -> StructuredResult[Any]:
        key = self.saved.key(self.model, system, user, schema.__name__)
        if key not in self.saved.data:
            self.saved.allow("translation")
            out = await self.real.structured(system=system, user=user, schema=schema, tier=tier)
            self.saved.save(key, {"value": out.value.model_dump(mode="json"), "model": out.model})
        found = self.saved.data[key]
        return StructuredResult(value=schema.model_validate(found["value"]), model=found["model"])


class SavingReranker:
    def __init__(self, real: Reranker, saved: SavedAnswers, model: str) -> None:
        self.real, self.saved, self.model = real, saved, model

    async def rerank(self, query: str, passages: Sequence[str]) -> Reranking:
        key = self.saved.key(self.model, query, list(passages))
        if key not in self.saved.data:
            self.saved.allow("judge")
            self.saved.save(key, asdict(await self.real.rerank(query, passages)))
        return Reranking(**self.saved.data[key])
