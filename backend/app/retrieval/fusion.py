"""Pure ranking helpers: which texts to search with, and Reciprocal Rank Fusion."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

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


@dataclass(frozen=True)
class SearchText:
    """One wording of the question. Meaning is compared with every document; keywords only
    with documents in the wording's own language: elsewhere, words like "a" and "at" match
    by accident (translation.md #7)."""

    text: str
    only_language: str | None = None  # None: any language, except the ones below
    skip_languages: frozenset[str] = frozenset()


def search_texts(
    query: str,
    translations: Mapping[str, str],
    query_language: str | None,
    glossary: Iterable[tuple[str, Sequence[str]]],
) -> list[SearchText]:
    """The question as asked first, then its translations; each with its glossary variant."""

    def same(a: str, b: str) -> bool:
        return a.casefold().split() == b.casefold().split()

    others = {code: text for code, text in translations.items() if not same(text, query)}
    skip = frozenset(others) - {query_language} if query_language else frozenset()
    texts = [SearchText(query, skip_languages=skip)]
    texts += [SearchText(text, only_language=code) for code, text in others.items()]
    terms = list(glossary)
    return [replace(t, text=variant) for t in texts for variant in expand_query(t.text, terms)]
