"""Retrieval queries. Every search goes through `allowed()`: the hard filter (SPEC §9.2)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, Text, bindparam, cast, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB, TSQUERY, aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.knowledge.models import (
    Chunk,
    ChunkEmbedding,
    Document,
    DocumentVersion,
    GlossaryTerm,
    RelationKind,
    ScopeField,
    Section,
    SectionRef,
    VersionRelation,
    VersionStatus,
)
from app.retrieval.fusion import SearchText

CANDIDATES = 50  # per ranked list
# A word is rare if it is in at most this many passages, or this share of them.
RARE_PASSAGES = 3
RARE_SHARE = 0.01


@dataclass(frozen=True)
class Filter:
    workspace_id: uuid.UUID
    jurisdictions: Sequence[str]
    event_date: date
    scope: dict[str, str]
    # Only for finding out whether a missing value matters (context.md #3): scope fields we
    # don't know match anything. Text found this way is never returned.
    ignore_unknown_scope: bool = False


# A chunk's scope value must be '*' or the requester's. Unknown (NULL) never matches.
_SCOPE_STRICT = """NOT EXISTS (
    SELECT 1 FROM jsonb_each_text(chunks.scope) AS s(key, value)
    WHERE s.value <> '*' AND s.value IS DISTINCT FROM (CAST(:req_scope AS jsonb) ->> s.key))"""
_SCOPE_RELAXED = """NOT EXISTS (
    SELECT 1 FROM jsonb_each_text(chunks.scope) AS s(key, value)
    WHERE s.value <> '*' AND s.value <> (CAST(:req_scope AS jsonb) ->> s.key))"""


def allowed(f: Filter) -> list[ColumnElement[bool]]:
    scope_sql = _SCOPE_RELAXED if f.ignore_unknown_scope else _SCOPE_STRICT
    scope = text(scope_sql).bindparams(bindparam("req_scope", f.scope, type_=JSONB))
    return [
        Chunk.workspace_id == f.workspace_id,
        Chunk.version_status == VersionStatus.PUBLISHED,
        Chunk.jurisdiction_code.in_(f.jurisdictions),
        Chunk.effective_from <= f.event_date,
        or_(Chunk.effective_to.is_(None), Chunk.effective_to > f.event_date),
        scope,  # type: ignore[list-item]
    ]


async def passages_after_each_cut(session: AsyncSession, f: Filter) -> dict[str, int]:
    """For the map: the same conditions as `allowed()`, one after the other."""
    workspace, published, place, starts, ends, scope = allowed(f)
    row = (
        await session.execute(
            select(
                func.count().label("published"),
                func.count().filter(place).label("place"),
                func.count().filter(place, starts, ends).label("date"),
                func.count().filter(place, starts, ends, scope).label("scope"),
            ).where(workspace, published)
        )
    ).one()
    return dict(row._mapping)


async def count_allowed(session: AsyncSession, f: Filter, model: str) -> tuple[int, int]:
    """(allowed chunks, those without a vector for this model)."""
    row = (
        await session.execute(
            select(func.count(), func.count().filter(ChunkEmbedding.chunk_id.is_(None)))
            .select_from(Chunk)
            .outerjoin(
                ChunkEmbedding,
                (ChunkEmbedding.chunk_id == Chunk.id) & (ChunkEmbedding.model == model),
            )
            .where(*allowed(f))
        )
    ).one()
    return row[0], row[1]


_language = func.lower(func.split_part(Document.language, "-", 1))  # primary tag: "de"


def _in_language(query: SearchText) -> list[ColumnElement[bool]]:
    documents = select(Document.id)
    if query.only_language is not None:
        documents = documents.where(_language == query.only_language)
    elif query.skip_languages:
        documents = documents.where(_language.not_in(query.skip_languages))
    else:
        return []
    return [Chunk.document_id.in_(documents)]


async def allowed_languages(session: AsyncSession, f: Filter) -> list[str]:
    """Primary language tags ("de") of the documents this person may see, most text first."""
    stmt = (
        select(_language)
        .select_from(Chunk)
        .join(Document, Document.id == Chunk.document_id)
        .where(*allowed(f))
        .group_by(_language)
        .order_by(func.count().desc(), _language)
    )
    return list((await session.scalars(stmt)).all())


async def vector_ranking(
    session: AsyncSession, f: Filter, model: str, vector: list[float]
) -> list[uuid.UUID]:
    """Exact search over the allowed chunks (no index needed while that set is small)."""
    pool = (
        select(Chunk.id, ChunkEmbedding.embedding)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
        .where(*allowed(f), ChunkEmbedding.model == model)
        .cte("pool")
        .prefix_with("MATERIALIZED")
    )
    distance = pool.c.embedding.cosine_distance(vector)
    stmt = select(pool.c.id).order_by(distance, pool.c.id).limit(CANDIDATES)
    return list((await session.scalars(stmt)).all())


async def keyword_ranking(session: AsyncSession, f: Filter, query: SearchText) -> list[uuid.UUID]:
    """Passages with the question's rare words: names and codes ("COBRA", "§ 13").

    Rare among the passages this person may see. Common words ("day", "pay") match by accident,
    and in rank fusion such a match counts as much as one by meaning (ADR-0015).
    """
    pool = (
        select(Chunk.id, Chunk.tsv, Chunk.ts_config)
        .where(*allowed(f), *_in_language(query))
        .cte("pool")
        .prefix_with("MATERIALIZED")
    )
    configs = select(pool.c.ts_config).distinct().subquery()
    lexemes = func.tsvector_to_array(func.to_tsvector(configs.c.ts_config, query.text))
    words = select(configs.c.ts_config, func.unnest(lexemes).label("word")).subquery()
    is_word = cast(func.quote_literal(words.c.word), TSQUERY)
    matches = (
        select(pool.c.id, func.count().over(partition_by=words.c.word).label("passages"))
        .join(words, words.c.ts_config == pool.c.ts_config)
        .where(pool.c.tsv.bool_op("@@")(is_word))
        .subquery()
    )
    size = select(func.count()).select_from(pool).scalar_subquery()
    stmt = (
        select(matches.c.id)
        .where(matches.c.passages <= func.greatest(RARE_PASSAGES, size * RARE_SHARE))
        .group_by(matches.c.id)
        .order_by(func.sum(1.0 / matches.c.passages).desc(), matches.c.id)
        .limit(CANDIDATES)
    )
    return list((await session.scalars(stmt)).all())


async def chunks_by_id(session: AsyncSession, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Chunk]:
    rows = await session.scalars(select(Chunk).where(Chunk.id.in_(ids)))
    return {c.id: c for c in rows}


async def load_hits(
    session: AsyncSession, ids: Sequence[uuid.UUID], f: Filter | None = None
) -> Sequence[Any]:
    """Without a filter only to show again what was already found (runs.md #23)."""
    stmt = (
        select(Chunk, Section, DocumentVersion.version_number, Document.title)
        .join(Section, Section.id == Chunk.section_id)
        .join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_(ids), *(allowed(f) if f else []))
    )
    return (await session.execute(stmt)).all()


async def linked_sections(
    session: AsyncSession, f: Filter, section_ids: Sequence[uuid.UUID]
) -> Sequence[Any]:
    """One cross-reference hop. The target must pass the filter too (retrieval.md #3)."""
    applies = select(Chunk.id).where(*allowed(f), Chunk.section_id == Section.id).exists()
    stmt = (
        select(SectionRef.from_section_id, SectionRef.target_text, Section.id)
        .join(Section, Section.id == SectionRef.to_section_id)
        .where(SectionRef.from_section_id.in_(section_ids), applies)
        .order_by(Section.ordinal)
    )
    return (await session.execute(stmt)).all()


async def section_texts(session: AsyncSession, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = await session.execute(select(Section.id, Section.text).where(Section.id.in_(ids)))
    return {i: t for i, t in rows.all()}


async def contents_fingerprint(session: AsyncSession, f: Filter) -> str:
    """Changes when a passage starts or stops applying (runs.md #16)."""
    ids = func.string_agg(cast(Chunk.id, Text), aggregate_order_by(literal(",", Text), Chunk.id))
    stmt = select(func.md5(ids))
    return await session.scalar(stmt.where(*allowed(f))) or "nothing"


async def scope_fields(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, list[str]]:
    stmt = select(ScopeField).where(ScopeField.workspace_id == workspace_id)
    return {f.key: f.allowed_values for f in await session.scalars(stmt.order_by(ScopeField.key))}


async def glossary(session: AsyncSession, workspace_id: uuid.UUID) -> list[tuple[str, list[str]]]:
    stmt = select(GlossaryTerm).where(GlossaryTerm.workspace_id == workspace_id)
    rows = await session.scalars(stmt.order_by(GlossaryTerm.term))
    return [(t.term, t.synonyms) for t in rows]


async def overrides(
    session: AsyncSession, f: Filter
) -> dict[tuple[uuid.UUID, uuid.UUID], uuid.UUID]:
    """(replaced document, topic) → the version in force for this requester that replaces it.

    Only topics the replacing version covers, in text that applies to this person (ADR-0009).
    Relations point at versions, but cover the whole target document, so an override survives
    a new version of it (precedence.md #3).
    """
    target = aliased(DocumentVersion)
    covered = (
        select(Chunk.version_id, Chunk.topic_id)
        .where(*allowed(f), Chunk.topic_id.is_not(None))
        .distinct()
        .subquery()
    )
    stmt = (
        select(target.document_id, covered.c.topic_id, VersionRelation.from_version_id)
        .join(target, target.id == VersionRelation.to_version_id)
        .join(DocumentVersion, DocumentVersion.id == VersionRelation.from_version_id)
        .join(covered, covered.c.version_id == VersionRelation.from_version_id)
        .where(
            VersionRelation.workspace_id == f.workspace_id,
            VersionRelation.kind == RelationKind.SUPERSEDES,
            target.document_id != DocumentVersion.document_id,
        )
        .order_by(VersionRelation.from_version_id)
    )
    return {(doc, topic): by for doc, topic, by in (await session.execute(stmt)).all()}
