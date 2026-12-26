"""Reranker interface (ADR-0004, ADR-0008). docs/failure-modes/reranking.md."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class RerankerError(Exception):
    """The passages couldn't be judged. Callers keep the search order and say so."""


@dataclass(frozen=True)
class Reranking:
    scores: list[float]  # one per passage, in the order given
    relevant_from: float  # passages scoring below this don't help answer the question
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


class Reranker(Protocol):
    async def rerank(self, query: str, passages: Sequence[str]) -> Reranking: ...
