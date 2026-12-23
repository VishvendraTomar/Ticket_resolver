"""Pure ranking helpers: Reciprocal Rank Fusion and glossary expansion."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence

RRF_K = 60  # the constant from the original RRF paper; not tuned


def rrf(rankings: Sequence[Sequence[uuid.UUID]], k: int = RRF_K) -> list[tuple[uuid.UUID, float]]:
    """Fuse ranked id lists. Ties are broken by id, so results are repeatable."""
    scores: dict[uuid.UUID, float] = defaultdict(float)
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] += 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda pair: (-pair[1], str(pair[0])))


def expand_query(query: str, glossary: Iterable[tuple[str, Sequence[str]]]) -> list[str]:
    """The query, plus a second one with the glossary's other words for what it mentions."""
    lowered = query.casefold()
    extra: list[str] = []
    for term, synonyms in glossary:
        group = [term, *synonyms]
        present = [w for w in group if re.search(rf"\b{re.escape(w.casefold())}\b", lowered)]
        if present:
            extra += [w for w in group if w not in present and w not in extra]
    return [query, f"{query} {' '.join(extra)}"] if extra else [query]
