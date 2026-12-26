"""Retrieval (SPEC §9): context → hard filter → hybrid search → fusion → expansion →
precedence → reranking. docs/failure-modes/retrieval.md, translation.md, precedence.md,
reranking.md.

Each stage is a function whose result can be saved as JSON, so a question can continue after a
failure. app/questions/service.py runs them in order; only it writes to the logbook.

Not here yet (rest of M3): the rest of query understanding, calibrated evidence score.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.context.schemas import RequesterContext
from app.context.service import build_context
from app.core.errors import Conflict
from app.knowledge.jurisdictions import JurisdictionTree, load_tree
from app.knowledge.models import JurisdictionLevel
from app.providers.reranker.base import Reranker, RerankerError
from app.retrieval import repo
from app.retrieval.fusion import SearchText, rrf, search_texts
from app.retrieval.schemas import (
    Hit,
    LinkedSection,
    RetrieveIn,
    RetrieveOut,
    RetrieveStatus,
    RetrieveTrace,
)
from app.retrieval.translate import QueryTranslations
from app.tenancy.models import Workspace

# A missing value "matters" if one of this many top results depends on it.
CLARIFY_TOP = 3
RERANK_TOP = 50  # SPEC §9.5
JUDGE_TIMEOUT_SECONDS = 30.0  # someone is waiting; then continue without the judge

log = logging.getLogger(__name__)


# --- Who is asking, and what applies to them ------------------------------------------------


@dataclass(frozen=True)
class Asked:
    """The question, the person, and this workspace's settings. Cheap: rebuilt, never saved."""

    body: RetrieveIn
    context: RequesterContext
    tree: JurisdictionTree
    fields: dict[str, list[str]]
    glossary: list[tuple[str, list[str]]]
    model: str
    filter: repo.Filter
    states: list[str]  # states that could apply, when the person's state isn't known


async def understand(
    session: AsyncSession, workspace_id: uuid.UUID, body: RetrieveIn, today: date, model_key: str
) -> Asked:
    """Raises Unprocessable for facts that don't exist, Conflict for a wrong server setting."""
    tree = await load_tree(session)
    fields = await repo.scope_fields(session, workspace_id)
    context = build_context(body.requester, tree, fields, today=today)
    workspace = await session.get_one(Workspace, workspace_id)
    model = workspace.active_embedding_model or model_key
    if model != model_key:
        raise Conflict(f"This workspace is indexed with {model}, but the server uses {model_key}")
    states = [
        code
        for code, parent in tree.parents.items()
        if context.state is None
        and parent == context.country
        and tree.levels[code] is JurisdictionLevel.STATE
    ]
    return Asked(
        body=body,
        context=context,
        tree=tree,
        fields=fields,
        glossary=await repo.glossary(session, workspace_id),
        model=model,
        filter=repo.Filter(workspace_id, context.chain, context.event_date, context.scope),
        states=states,
    )


def _wider(asked: Asked) -> repo.Filter:
    """Also what would apply if we knew the missing state or scope values."""
    f = asked.filter
    return replace(f, jurisdictions=[*f.jurisdictions, *asked.states], ignore_unknown_scope=True)


class Applies(BaseModel):
    """What this person's question may be answered from."""

    fingerprint: str  # changes when anything that could change the result does (runs.md #16)
    allowed_chunks: int
    chunks_without_embedding: int
    languages: list[str]
    cuts: dict[str, int]  # passages left after each condition, in order


async def applies(session: AsyncSession, asked: Asked) -> Applies:
    allowed, missing = await repo.count_allowed(session, asked.filter, asked.model)
    replaced = await repo.overrides(session, asked.filter)
    contents = await repo.contents_fingerprint(session, _wider(asked))
    overridden = sorted(f"{doc}/{topic}/{by}" for (doc, topic), by in replaced.items())
    return Applies(
        fingerprint=f"{contents}:{missing}:{','.join(overridden)}",
        allowed_chunks=allowed,
        chunks_without_embedding=missing,
        languages=await repo.allowed_languages(session, asked.filter),
        cuts=await repo.passages_after_each_cut(session, asked.filter),
    )


# --- Search -------------------------------------------------------------------------------------


class Found(BaseModel):
    queries: list[str]
    ranked: list[tuple[uuid.UUID, float]]  # chunk, fused score
    clarify: list[str]  # missing values that would change the top results


def queries_for(asked: Asked, translated: QueryTranslations) -> list[SearchText]:
    return search_texts(
        asked.body.query, translated.texts, translated.question_language, asked.glossary
    )


async def _search(
    session: AsyncSession,
    f: repo.Filter,
    model: str,
    queries: list[SearchText],
    vectors: list[list[float]],
) -> list[tuple[uuid.UUID, float]]:
    rankings = []
    for query, vector in zip(queries, vectors, strict=True):
        rankings.append(await repo.vector_ranking(session, f, model, vector))
        rankings.append(await repo.keyword_ranking(session, f, query))
    return rrf(rankings)


async def search(
    session: AsyncSession, asked: Asked, queries: list[SearchText], vectors: list[list[float]]
) -> Found:
    return Found(
        queries=[q.text for q in queries],
        ranked=await _search(session, asked.filter, asked.model, queries, vectors),
        clarify=await _what_matters(session, asked, queries, vectors),
    )


async def _what_matters(
    session: AsyncSession, asked: Asked, queries: list[SearchText], vectors: list[list[float]]
) -> list[str]:
    """Missing values that would change the top results (context.md #3). Names only."""
    scope = asked.context.scope
    if not asked.states and not (asked.fields.keys() - scope.keys()):
        return []
    top = (await _search(session, _wider(asked), asked.model, queries, vectors))[:CLARIFY_TOP]
    missing: set[str] = set()
    for chunk in (await repo.chunks_by_id(session, [i for i, _ in top])).values():
        if chunk.jurisdiction_code in asked.states:
            missing.add("state")
        missing |= {k for k, v in chunk.scope.items() if v != "*" and k not in scope}
    return sorted(missing)


# --- Judge --------------------------------------------------------------------------------------


class Judged(BaseModel):
    scores: dict[uuid.UUID, float]  # per candidate
    relevant_from: float
    model: str
    input_tokens: int
    output_tokens: int


async def load(session: AsyncSession, asked: Asked, found: Found) -> list[Hit]:
    """What the search found, best first, with the text; replaced rules are marked."""
    scores = dict(found.ranked)
    replaced = await repo.overrides(session, asked.filter)
    rows = await repo.load_hits(session, list(scores), asked.filter)
    hits = [_hit(row, asked.tree, scores[row[0].id]) for row in rows]
    for hit in hits:
        if hit.topic_id is not None:
            hit.overridden_by_version_id = replaced.get((hit.document_id, hit.topic_id))
    return sorted(hits, key=lambda h: (-h.score, str(h.chunk_id)))


def candidates(hits: list[Hit], limit: int) -> list[Hit]:
    applicable, overridden = _by_force(hits)
    overridden = overridden[:limit]
    return [*applicable[: RERANK_TOP - len(overridden)], *overridden]


def _by_force(hits: list[Hit]) -> tuple[list[Hit], list[Hit]]:
    return (
        [h for h in hits if h.overridden_by_version_id is None],
        [h for h in hits if h.overridden_by_version_id is not None],
    )


async def judge(reranker: Reranker, query: str, hits: list[Hit]) -> Judged | None:
    """None when the judge is down: the search order is kept, and the trace says so."""
    passages = [
        f"{' › '.join([h.document_title, *h.heading_path])}\n{h.text}"  # what a reader sees
        for h in hits
    ]
    try:
        async with asyncio.timeout(JUDGE_TIMEOUT_SECONDS):
            result = await reranker.rerank(query, passages)
    except (RerankerError, TimeoutError) as exc:
        log.warning("reranker failed, keeping the search order: %s", str(exc) or "too slow")
        return None
    return Judged(
        scores={h.chunk_id: s for h, s in zip(hits, result.scores, strict=True)},
        relevant_from=result.relevant_from,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
    )


# --- Decide -------------------------------------------------------------------------------------


class Link(BaseModel):
    section_id: uuid.UUID
    target_text: str


class Pick(BaseModel):
    chunk_id: uuid.UUID
    score: float
    relevance: float | None
    overridden_by_version_id: uuid.UUID | None
    links: list[Link] = []


class Considered(BaseModel):
    """A passage good enough to be judged. `kept` is false when the judge dropped it."""

    chunk_id: uuid.UUID
    kept: bool


class Outcome(BaseModel):
    """What was returned and why: ids, not copies of the text (runs.md #23)."""

    status: RetrieveStatus
    context: RequesterContext
    clarify: list[str]
    hits: list[Pick]
    overridden: list[Pick]
    check_override: bool
    trace: RetrieveTrace
    considered: list[Considered] = []  # to see later where a rule disappeared (journey.py)


def unknown_country(asked: Asked) -> Outcome:
    """Never fall back to Global (context.md #1)."""
    return Outcome(
        status=RetrieveStatus.NEEDS_CONTEXT,
        context=asked.context,
        clarify=["country"],
        hits=[],
        overridden=[],
        check_override=False,
        trace=RetrieveTrace(
            queries=[asked.body.query],
            embedding_model=asked.model,
            allowed_chunks=0,
            chunks_without_embedding=0,
        ),
    )


async def decide(
    session: AsyncSession,
    asked: Asked,
    applicable_text: Applies,
    translated: QueryTranslations,
    found: Found,
    hits: list[Hit],
    judged: Judged | None,
) -> Outcome:
    limit = asked.body.limit
    trace = RetrieveTrace(
        queries=found.queries,
        untranslated=translated.untranslated,
        translation_model=translated.model,
        embedding_model=asked.model,
        allowed_chunks=applicable_text.allowed_chunks,
        chunks_without_embedding=applicable_text.chunks_without_embedding,
    )
    applicable, overridden = _by_force(hits)
    check_override = False
    considered = [Considered(chunk_id=h.chunk_id, kept=True) for h in candidates(hits, limit)]
    if judged is not None:
        trace.reranked, trace.reranker_model = True, judged.model
        trace.reranker_input_tokens = judged.input_tokens
        trace.reranker_output_tokens = judged.output_tokens
        for hit in hits:
            hit.relevance = judged.scores.get(hit.chunk_id)
        # Best first, without the ones that don't help. Stable: ties keep the search order.
        relevant = sorted(
            (h for h in candidates(hits, limit) if (h.relevance or 0) >= judged.relevant_from),
            key=lambda h: -(h.relevance or 0),
        )
        applicable, _ = _by_force(relevant)
        kept = {h.chunk_id for h in relevant}
        considered = [c.model_copy(update={"kept": c.chunk_id in kept}) for c in considered]
        # Best first, so a replaced rule on top fits strictly better than any rule in force.
        check_override = _best(relevant) > _best(applicable)
    applicable, overridden = applicable[:limit], overridden[:limit]

    if applicable:
        status = RetrieveStatus.OK
    elif found.clarify:
        status = RetrieveStatus.NEEDS_CONTEXT
    elif check_override:  # precedence.md #7
        status = RetrieveStatus.ONLY_OVERRIDDEN
    else:
        status = RetrieveStatus.NO_EVIDENCE

    links: dict[uuid.UUID, list[Link]] = defaultdict(list)
    for source, target_text, section_id in await repo.linked_sections(
        session, asked.filter, [h.section_id for h in applicable]
    ):
        links[source].append(Link(section_id=section_id, target_text=target_text))

    def pick(h: Hit) -> Pick:
        return Pick(
            chunk_id=h.chunk_id,
            score=h.score,
            relevance=h.relevance,
            overridden_by_version_id=h.overridden_by_version_id,
        )

    return Outcome(
        status=status,
        context=asked.context,
        clarify=found.clarify,
        hits=[pick(h).model_copy(update={"links": links[h.section_id]}) for h in applicable],
        overridden=[pick(h) for h in overridden],
        check_override=check_override,
        trace=trace,
        considered=considered,
    )


def _best(judged: list[Hit]) -> float:
    return max((h.relevance or 0 for h in judged), default=0)


# --- Show ---------------------------------------------------------------------------------------


async def show(session: AsyncSession, question_id: uuid.UUID, outcome: Outcome) -> RetrieveOut:
    """The same for a new answer and for one looked up later."""
    picks = [*outcome.hits, *outcome.overridden]
    tree = await load_tree(session)
    rows = {row[0].id: row for row in await repo.load_hits(session, [p.chunk_id for p in picks])}
    texts = await repo.section_texts(session, [k.section_id for p in picks for k in p.links])

    def hit(p: Pick) -> Hit:
        out = _hit(rows[p.chunk_id], tree, p.score)
        out.relevance = p.relevance
        out.overridden_by_version_id = p.overridden_by_version_id
        out.linked = [
            LinkedSection(
                section_id=k.section_id, target_text=k.target_text, text=texts[k.section_id]
            )
            for k in p.links
        ]
        return out

    return RetrieveOut(
        question_id=question_id,
        status=outcome.status,
        context=outcome.context,
        clarify=outcome.clarify,
        hits=[hit(p) for p in outcome.hits],
        overridden=[hit(p) for p in outcome.overridden],
        check_override=outcome.check_override,
        trace=outcome.trace,
    )


def _hit(row: Any, tree: JurisdictionTree, score: float) -> Hit:
    chunk, section, number, title = row
    return Hit(
        chunk_id=chunk.id,
        text=chunk.text,
        section_id=section.id,
        section_text=section.text,
        heading_path=section.heading_path,
        clause_number=section.clause_number,
        document_id=chunk.document_id,
        document_title=title,
        version_id=chunk.version_id,
        version_number=number,
        effective_from=chunk.effective_from,
        effective_to=chunk.effective_to,
        jurisdiction_code=chunk.jurisdiction_code,
        level=tree.levels[chunk.jurisdiction_code],
        scope=chunk.scope,
        topic_id=chunk.topic_id,
        score=score,
        linked=[],
    )
