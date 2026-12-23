"""Retrieval (SPEC §9): context → hard filter → hybrid search → fusion → expansion →
precedence → reranking. docs/failure-modes/retrieval.md, translation.md, precedence.md,
reranking.md.

Not here yet (rest of M3): the rest of query understanding, calibrated evidence score.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import replace

from sqlalchemy.ext.asyncio import AsyncSession

from app.context.schemas import RequesterContext
from app.context.service import build_context
from app.core.errors import Conflict
from app.knowledge import service as knowledge
from app.knowledge.jurisdictions import JurisdictionTree, load_tree
from app.knowledge.models import JurisdictionLevel
from app.providers.embeddings.base import Embedder, InputType
from app.providers.llm.base import LLM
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
from app.retrieval.translate import translate_query
from app.tenancy.models import Workspace
from app.tenancy.service import WorkspaceAccess

# A missing value "matters" if one of this many top results depends on it.
CLARIFY_TOP = 3
RERANK_TOP = 50  # SPEC §9.5

log = logging.getLogger(__name__)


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


async def retrieve(
    session: AsyncSession,
    access: WorkspaceAccess,
    embedder: Embedder,
    llm: LLM,
    reranker: Reranker | None,
    body: RetrieveIn,
) -> RetrieveOut:
    tree = await load_tree(session)
    fields = {f.key: f.allowed_values for f in await knowledge.list_scope_fields(session, access)}
    context = build_context(body.requester, tree, fields)

    workspace = await session.get_one(Workspace, access.workspace_id)
    model = workspace.active_embedding_model or embedder.model_key
    if model != embedder.model_key:
        raise Conflict(
            f"This workspace is indexed with {model}, but the server uses {embedder.model_key}"
        )
    glossary = [(t.term, t.synonyms) for t in await knowledge.list_glossary(session, access)]
    trace = RetrieveTrace(
        queries=[body.query], embedding_model=model, allowed_chunks=0, chunks_without_embedding=0
    )

    if context.country is None:  # never fall back to Global (context.md #1)
        return _out(RetrieveStatus.NEEDS_CONTEXT, context, ["country"], [], [], trace)

    f = repo.Filter(access.workspace_id, context.chain, context.event_date, context.scope)
    trace.allowed_chunks, trace.chunks_without_embedding = await repo.count_allowed(
        session, f, model
    )
    languages = await repo.allowed_languages(session, f)
    translated = await translate_query(llm, body.query, languages)
    trace.untranslated, trace.translation_model = translated.untranslated, translated.model
    queries = search_texts(body.query, translated.texts, translated.question_language, glossary)
    trace.queries = [q.text for q in queries]
    vectors = await embedder.embed(trace.queries, InputType.QUERY)
    fused = await _search(session, f, model, queries, vectors)
    clarify = await _what_matters(session, f, tree, context, fields, model, queries, vectors)
    hits = await _load(session, f, tree, fused)
    applicable = [h for h in hits if h.overridden_by_version_id is None]
    overridden = [h for h in hits if h.overridden_by_version_id is not None][: body.limit]
    check_override = False
    if reranker is not None and hits:
        candidates = [*applicable[: RERANK_TOP - len(overridden)], *overridden]
        relevant = await _judge(reranker, body.query, candidates, trace)
        applicable = [h for h in relevant if h.overridden_by_version_id is None]
        # Best first, so a replaced rule on top fits strictly better than any rule in force.
        check_override = trace.reranked and _best(relevant) > _best(applicable)
    applicable = applicable[: body.limit]
    await _attach_links(session, f, applicable)

    if applicable:
        status = RetrieveStatus.OK
    elif clarify:
        status = RetrieveStatus.NEEDS_CONTEXT
    elif check_override:  # precedence.md #7
        status = RetrieveStatus.ONLY_OVERRIDDEN
    else:
        status = RetrieveStatus.NO_EVIDENCE
    out = _out(status, context, clarify, applicable, overridden, trace)
    out.check_override = check_override
    return out


def _best(judged: list[Hit]) -> float:
    return max((h.relevance or 0 for h in judged), default=0)


def _out(
    status: RetrieveStatus,
    context: RequesterContext,
    clarify: list[str],
    hits: list[Hit],
    overridden: list[Hit],
    trace: RetrieveTrace,
) -> RetrieveOut:
    return RetrieveOut(
        status=status,
        context=context,
        clarify=clarify,
        hits=hits,
        overridden=overridden,
        trace=trace,
    )


async def _judge(
    reranker: Reranker, query: str, hits: list[Hit], trace: RetrieveTrace
) -> list[Hit]:
    """Best first, without the ones that don't help. An outage changes nothing but the trace."""
    passages = [
        f"{' › '.join([h.document_title, *h.heading_path])}\n{h.text}"  # what a reader sees
        for h in hits
    ]
    try:
        result = await reranker.rerank(query, passages)
    except RerankerError as exc:
        log.warning("reranker failed, keeping the search order: %s", exc)
        return hits
    trace.reranked, trace.reranker_model = True, result.model
    trace.reranker_input_tokens = result.input_tokens
    trace.reranker_output_tokens = result.output_tokens
    for hit, score in zip(hits, result.scores, strict=True):
        hit.relevance = score
    relevant = [h for h, s in zip(hits, result.scores, strict=True) if s >= result.relevant_from]
    return sorted(relevant, key=lambda h: -(h.relevance or 0))  # stable: ties keep search order


async def _what_matters(
    session: AsyncSession,
    f: repo.Filter,
    tree: JurisdictionTree,
    context: RequesterContext,
    fields: dict[str, list[str]],
    model: str,
    queries: list[SearchText],
    vectors: list[list[float]],
) -> list[str]:
    """Missing values that would change the top results (context.md #3). Names only."""
    states = (
        [
            code
            for code, parent in tree.parents.items()
            if parent == context.country and tree.levels[code] is JurisdictionLevel.STATE
        ]
        if context.state is None
        else []
    )
    if not states and not (fields.keys() - context.scope.keys()):
        return []
    wider = replace(f, jurisdictions=[*f.jurisdictions, *states], ignore_unknown_scope=True)
    top = (await _search(session, wider, model, queries, vectors))[:CLARIFY_TOP]
    missing: set[str] = set()
    for chunk in (await repo.chunks_by_id(session, [i for i, _ in top])).values():
        if chunk.jurisdiction_code in states:
            missing.add("state")
        missing |= {k for k, v in chunk.scope.items() if v != "*" and k not in context.scope}
    return sorted(missing)


async def _load(
    session: AsyncSession,
    f: repo.Filter,
    tree: JurisdictionTree,
    fused: list[tuple[uuid.UUID, float]],
) -> list[Hit]:
    scores = dict(fused)
    replaced = await repo.overrides(session, f)
    hits = [
        Hit(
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
            score=scores[chunk.id],
            linked=[],
            overridden_by_version_id=(
                replaced.get((chunk.document_id, chunk.topic_id)) if chunk.topic_id else None
            ),
        )
        for chunk, section, number, title in await repo.load_hits(session, f, list(scores))
    ]
    return sorted(hits, key=lambda h: (-h.score, str(h.chunk_id)))


async def _attach_links(session: AsyncSession, f: repo.Filter, hits: list[Hit]) -> None:
    by_section: dict[uuid.UUID, list[LinkedSection]] = defaultdict(list)
    for source, target_text, section_id, section_text in await repo.linked_sections(
        session, f, [h.section_id for h in hits]
    ):
        by_section[source].append(
            LinkedSection(section_id=section_id, target_text=target_text, text=section_text)
        )
    for hit in hits:
        hit.linked = by_section[hit.section_id]
