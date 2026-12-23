"""Scripted reranker for tests: a function from (query, passage) to a grade, or an outage."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from app.providers.reranker.base import RerankerError, Reranking


class FakeReranker:
    def __init__(
        self, grade: Callable[[str, str], float] = lambda _q, _p: 3.0, *, down: bool = False
    ) -> None:
        self.grade = grade
        self.down = down
        self.calls: list[tuple[str, list[str]]] = []

    async def rerank(self, query: str, passages: Sequence[str]) -> Reranking:
        self.calls.append((query, list(passages)))
        if self.down:
            raise RerankerError("fake outage")
        return Reranking([self.grade(query, p) for p in passages], 2.0, "fake/scripted")
