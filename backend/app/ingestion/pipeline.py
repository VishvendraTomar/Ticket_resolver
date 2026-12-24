"""Ingestion jobs (ADR-0007, ADR-0012). Called by Celery tasks (workers/) and directly by tests.

Two jobs, each keyed by version id and safe to run again:
- ingest_version: read → split → tag, ending in `awaiting_review` (a human confirms tags next).
- embed_version: context headers, full-text vectors, embeddings (with reuse), ending in `ready`.

Every step is written to the logbook (app/runs), in the same transaction as its result. A job
that continues after a failure reuses finished steps (docs/failure-modes/runs.md).

A job claims a lease on the version in a short transaction and renews it while it runs. It does
slow work (parsing, provider calls) with no transaction open, and writes only if it still holds
the lease. A concurrent or redelivered run sees the lease and skips (ingestion.md #5).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from pydantic import TypeAdapter
from sqlalchemy import CursorResult, bindparam, delete, func, insert, select, text, update
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.db import set_context
from app.ingestion import leases
from app.ingestion.chunking import chunk_section
from app.ingestion.header import content_hash, context_header, embedded_text, ts_config
from app.ingestion.refs import extract_refs, resolve_ref
from app.ingestion.sectioning import build_sections
from app.ingestion.tagging import SectionInput, Vocabulary, suggest_tags
from app.knowledge.jurisdictions import load_tree
from app.knowledge.models import (
    UNFINISHED,
    Chunk,
    ChunkEmbedding,
    Document,
    DocumentVersion,
    JobFailure,
    PipelineStatus,
    ScopeField,
    Section,
    SectionRef,
    Topic,
    VersionStatus,
)
from app.providers.embeddings.base import (
    Embedder,
    EmbeddingError,
    EmbeddingUnavailable,
    InputType,
)
from app.providers.llm.base import LLM
from app.providers.parser.base import ParsedDocument, ParseError, Parser
from app.providers.storage.base import Storage
from app.runs import service as logbook
from app.runs.models import ErrorKind
from app.tenancy.models import Workspace

SKIPPED = "skipped"
DONE = "done"
EMBED_BATCH = 64
MIN_TEXT_CHARS = 40
MAX_CRASHES = 3  # in a row, at the same step (runs.md #5)

# Raise this when sectioning.py, chunking.py or refs.py change what they produce, so that a
# document that failed before the change is split again (runs.md #4).
SPLIT_RULES = 1

# Worth retrying: provider hiccups and dropped connections. Everything else fails at once.
TRANSIENT = (EmbeddingUnavailable, OperationalError, InterfaceError, ConnectionError, TimeoutError)

log = logging.getLogger(__name__)
_parsed = TypeAdapter(ParsedDocument)


class LeaseLost(Exception):
    """Another run took over this version; this run's results are discarded."""


class KeepsCrashing(Exception):
    """The worker stopped again and again during the same step."""


@dataclass(frozen=True)
class Claim:
    run_id: uuid.UUID  # this worker's hold on the version
    logbook_id: uuid.UUID
    version: DocumentVersion
    document: Document


@asynccontextmanager
async def _tx(
    sm: async_sessionmaker[AsyncSession], workspace_id: uuid.UUID
) -> AsyncIterator[AsyncSession]:
    """One transaction in the version's workspace, as app_user (ADR-0002, ingestion.md #7)."""
    async with sm() as session, session.begin():
        await set_context(session, workspace_id=workspace_id)
        yield session


async def _lock(
    session: AsyncSession, version_id: uuid.UUID, *, skip_locked: bool
) -> DocumentVersion | None:
    stmt = (
        select(DocumentVersion)
        .where(DocumentVersion.id == version_id)
        .with_for_update(skip_locked=skip_locked)
    )
    return await session.scalar(stmt)


async def _claim(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
    allowed: set[PipelineStatus],
    start_status: PipelineStatus,
) -> Claim | None:
    async with _tx(sm, workspace_id) as session:
        version = await _lock(session, version_id, skip_locked=True)
        if version is None:
            return None  # locked by another run right now, or not in this workspace
        now = datetime.now(UTC)
        until = version.pipeline_lease_until
        if version.pipeline_run_id is not None and until is not None and until > now:
            return None  # another run holds the lease
        if version.status is not VersionStatus.DRAFT or version.pipeline_status not in allowed:
            return None
        version.pipeline_run_id = uuid.uuid4()
        version.pipeline_lease_until = now + leases.LEASE
        version.pipeline_status = start_status
        version.pipeline_error = None
        document = await session.get_one(Document, version.document_id)
        await session.flush()
        logbook_id = await logbook.open_run(session, workspace_id, version_id)
        session.expunge_all()
        return Claim(version.pipeline_run_id, logbook_id, version, document)


async def _locked_with_lease(
    session: AsyncSession, version_id: uuid.UUID, run_id: uuid.UUID
) -> DocumentVersion:
    version = await _lock(session, version_id, skip_locked=False)
    if version is None or version.pipeline_run_id != run_id:
        raise LeaseLost(f"version {version_id}: lease lost")
    return version


def _release(version: DocumentVersion) -> None:
    version.pipeline_run_id = None
    version.pipeline_lease_until = None


async def _renew(
    sm: async_sessionmaker[AsyncSession], workspace_id: uuid.UUID, claim: Claim
) -> None:
    while True:
        await asyncio.sleep(leases.HEARTBEAT_SECONDS)
        try:
            async with _tx(sm, workspace_id) as session:
                await session.execute(
                    update(DocumentVersion)
                    .where(
                        DocumentVersion.id == claim.version.id,
                        DocumentVersion.pipeline_run_id == claim.run_id,
                    )
                    .values(pipeline_lease_until=datetime.now(UTC) + leases.LEASE)
                )
        except Exception as exc:  # a blip; the next renewal is still in time
            log.warning("lease not renewed for version %s: %s", claim.version.id, exc)


@asynccontextmanager
async def _held(
    sm: async_sessionmaker[AsyncSession], workspace_id: uuid.UUID, claim: Claim
) -> AsyncIterator[None]:
    """Keep the lease while the job runs, however long it takes (runs.md #7)."""
    task = asyncio.create_task(_renew(sm, workspace_id, claim))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@asynccontextmanager
async def _step(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    claim: Claim,
    name: str,
    status: PipelineStatus,
    key: str | None = None,
) -> AsyncIterator[uuid.UUID]:
    """One attempt in the logbook. The body calls `logbook.finish` in the transaction that saves
    its result. A killed worker leaves the attempt "running"; the next claim closes it."""
    crash: KeepsCrashing | None = None
    async with _tx(sm, workspace_id) as session:
        version = await _locked_with_lease(session, claim.version.id, claim.run_id)
        version.pipeline_status = status
        step_id, crashes = await logbook.start(session, workspace_id, claim.logbook_id, name, key)
        if crashes >= MAX_CRASHES:
            crash = KeepsCrashing(
                f"The worker stopped {crashes} times in a row at the step {name!r}: "
                "out of memory, over the time limit, or a crash"
            )
            await logbook.fail(session, step_id, ErrorKind.PERMANENT, str(crash))
    if crash is not None:
        raise crash
    try:
        yield step_id
    except LeaseLost:
        raise
    except Exception as exc:
        kind = ErrorKind.TEMPORARY if isinstance(exc, TRANSIENT) else ErrorKind.PERMANENT
        try:
            async with _tx(sm, workspace_id) as session:
                await _locked_with_lease(session, claim.version.id, claim.run_id)
                await logbook.fail(session, step_id, kind, f"{type(exc).__name__}: {exc}")
        except LeaseLost as lost:
            raise lost from exc  # our error says nothing about the run that took over
        except Exception as log_exc:  # the database is down too: the original error matters more
            log.warning("step %s not marked as failed: %s", name, log_exc)
        raise


# --- ingest ------------------------------------------------------------------------------


async def ingest_version(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
    *,
    parser: Parser,
    storage: Storage,
    llm: LLM,
) -> str:
    claim = await _claim(
        sm,
        workspace_id,
        version_id,
        # Not FAILED: a late message must not redo work after a failed embed (runs.md #11).
        {PipelineStatus.QUEUED, PipelineStatus.PARSING, PipelineStatus.TAGGING},
        PipelineStatus.PARSING,
    )
    if claim is None:
        return SKIPPED
    async with _held(sm, workspace_id, claim):
        read_key = logbook.fingerprint(claim.version.file_hash, parser.name)
        parsed = await _read(sm, workspace_id, claim, read_key, parser, storage)
        await _split(sm, workspace_id, claim, read_key, parsed)
        await _tag(sm, workspace_id, claim, llm)
    return DONE


async def _read(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    claim: Claim,
    key: str,
    parser: Parser,
    storage: Storage,
) -> ParsedDocument:
    async with _tx(sm, workspace_id) as session:
        saved = await logbook.saved_output(session, claim.logbook_id, "read", key)
    if saved is not None:
        return _parsed.validate_python(saved)

    version, max_pages = claim.version, get_settings().max_pages
    async with _step(sm, workspace_id, claim, "read", PipelineStatus.PARSING, key) as step_id:
        # Outside any transaction: OCR can take minutes.
        data = await storage.get(version.storage_key)
        parsed = await asyncio.to_thread(parser.parse, data, version.mime_type, version.file_name)
        if sum(len(b.text) for b in parsed.blocks) < MIN_TEXT_CHARS:
            raise ParseError(
                "No text extracted: the file may be empty, encrypted, or a scan that OCR "
                "couldn't read (parsing.md #4)"
            )
        if parsed.page_count and parsed.page_count > max_pages:
            raise ParseError(f"{parsed.page_count} pages is over the {max_pages}-page limit")
        async with _tx(sm, workspace_id) as session:
            await _locked_with_lease(session, version.id, claim.run_id)
            await logbook.finish(
                session,
                step_id,
                {
                    "parser": parsed.parser,
                    "pages": parsed.page_count,
                    "blocks": len(parsed.blocks),
                },
                output=_parsed.dump_python(parsed, mode="json"),
            )
    return parsed


async def _split(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    claim: Claim,
    read_key: str,
    parsed: ParsedDocument,
) -> None:
    """Replace this version's sections, chunks and references in one go (ingestion.md #4)."""
    settings = get_settings()
    version_id, document = claim.version.id, claim.document
    key = logbook.fingerprint(read_key, SPLIT_RULES, settings.ocr_min_confidence)
    async with _tx(sm, workspace_id) as session:
        if await logbook.reusable(session, claim.logbook_id, "split", key):
            return

    async with _step(sm, workspace_id, claim, "split", PipelineStatus.PARSING, key) as step_id:
        sectioned = build_sections(parsed.blocks)
        warnings = list(parsed.warnings) + sectioned.warnings
        chunks_per_section = []
        for section in sectioned.sections:
            drafts, chunk_warnings = chunk_section(section)
            chunks_per_section.append(drafts)
            warnings += chunk_warnings
        low_ocr = sorted(
            p for p, c in parsed.ocr_confidence.items() if c < settings.ocr_min_confidence
        )
        needs_review = bool(low_ocr)
        report: dict[str, Any] = {
            "parser": parsed.parser,
            "page_count": parsed.page_count,
            "blocks": len(parsed.blocks),
            "headings": sum(1 for b in parsed.blocks if b.kind == "heading"),
            "tables": sum(1 for b in parsed.blocks if b.kind == "table"),
            "sections": len(sectioned.sections),
            "chunks": sum(len(c) for c in chunks_per_section),
            "title": sectioned.title,
            "ocr": {
                "pages_ocrd": len(parsed.ocr_confidence),
                "min_confidence": round(min(parsed.ocr_confidence.values()), 3)
                if parsed.ocr_confidence
                else None,
                "low_confidence_pages": low_ocr,
                "threshold": settings.ocr_min_confidence,
            },
            "warnings": warnings,
            "needs_review": needs_review,
        }

        section_ids: list[uuid.UUID] = []
        async with _tx(sm, workspace_id) as session:
            v = await _locked_with_lease(session, version_id, claim.run_id)
            await session.execute(delete(Section).where(Section.version_id == version_id))
            config = ts_config(document.language)
            for ordinal, section in enumerate(sectioned.sections):
                sid = uuid.uuid4()
                section_ids.append(sid)
                session.add(
                    Section(
                        id=sid,
                        workspace_id=workspace_id,
                        version_id=version_id,
                        ordinal=ordinal,
                        heading_path=section.heading_path,
                        clause_number=section.clause_number,
                        title=section.title,
                        text=section.text,
                        token_count=section.token_count,
                        has_table=section.has_table,
                        page_start=section.page_start,
                    )
                )
            await session.flush()
            chunk_ordinal = 0
            for sid, drafts in zip(section_ids, chunks_per_section, strict=True):
                for draft in drafts:
                    session.add(
                        Chunk(
                            id=uuid.uuid4(),
                            workspace_id=workspace_id,
                            version_id=version_id,
                            section_id=sid,
                            ordinal=chunk_ordinal,
                            text=draft.text,
                            context_header="",
                            content_hash=content_hash("", draft.text),
                            token_count=draft.token_count,
                            ts_config=config,
                            document_id=document.id,
                            version_status=VersionStatus.DRAFT,
                            scope={},
                        )
                    )
                    chunk_ordinal += 1
            for i, section in enumerate(sectioned.sections):
                for target in extract_refs(section.text):
                    to = resolve_ref(target, sectioned.sections, exclude=i)
                    session.add(
                        SectionRef(
                            id=uuid.uuid4(),
                            workspace_id=workspace_id,
                            version_id=version_id,
                            from_section_id=section_ids[i],
                            target_text=target[:200],
                            to_section_id=section_ids[to] if to is not None else None,
                        )
                    )
            v.parse_report = report
            v.needs_review = needs_review
            v.tag_suggestions = {}
            v.tags_confirmed_at = None
            await session.flush()
            await logbook.finish(
                session, step_id, {"sections": report["sections"], "chunks": report["chunks"]}
            )


async def _tag(
    sm: async_sessionmaker[AsyncSession], workspace_id: uuid.UUID, claim: Claim, llm: LLM
) -> None:
    """Tag suggestions (tagging.md #3: an outage means none, not a failed document). Finishing
    this step finishes the job, so it needs no fingerprint: its result is never picked up again."""
    version_id, document = claim.version.id, claim.document
    async with _step(sm, workspace_id, claim, "tag", PipelineStatus.TAGGING) as step_id:
        async with _tx(sm, workspace_id) as session:
            sections = list(
                await session.scalars(
                    select(Section)
                    .where(Section.version_id == version_id)
                    .order_by(Section.ordinal)
                )
            )
            tree = await load_tree(session)
            topics = {
                t.key: (t.id, t.name)
                for t in await session.scalars(
                    select(Topic).where(Topic.workspace_id == workspace_id)
                )
            }
            fields = {
                f.key: f.allowed_values
                for f in await session.scalars(
                    select(ScopeField).where(ScopeField.workspace_id == workspace_id)
                )
            }
        vocab = Vocabulary(
            jurisdiction_codes=frozenset(tree.parents),
            topics={k: name for k, (_, name) in topics.items()},
            scope_fields=fields,
        )
        suggestions = await suggest_tags(
            llm,
            document_title=document.title,
            language=document.language,
            sections=[SectionInput(i, s.heading_path, s.text) for i, s in enumerate(sections)],
            vocab=vocab,
            max_sections=get_settings().tagging_max_sections,
        )
        # Store by section id and topic id, so the UI can prefill the review form.
        suggestions["sections"] = {
            str(sections[int(i)].id): _with_topic_id(v, topics)
            for i, v in suggestions["sections"].items()
        }
        suggestions["version"] = _with_topic_id(suggestions["version"], topics)

        async with _tx(sm, workspace_id) as session:
            v = await _locked_with_lease(session, version_id, claim.run_id)
            v.tag_suggestions = suggestions
            v.pipeline_status = PipelineStatus.AWAITING_REVIEW
            _release(v)
            await logbook.finish(
                session,
                step_id,
                {
                    "sections_with_suggestions": len(suggestions["sections"]),
                    "models": suggestions["models"],
                    "status": suggestions["status"],
                },
                degraded=suggestions["status"] != "ok",
            )
            # The sections exist now, and nothing splits this version again.
            await logbook.drop_outputs(session, claim.logbook_id)


def _with_topic_id(
    values: dict[str, Any], topics: dict[str, tuple[uuid.UUID, str]]
) -> dict[str, Any]:
    out = dict(values)
    if "topic" in out:
        out["topic_id"] = str(topics[out["topic"]][0])
    return out


# --- embed -------------------------------------------------------------------------------


async def embed_version(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
    *,
    embedder: Embedder,
) -> str:
    claim = await _claim(
        sm,
        workspace_id,
        version_id,
        {PipelineStatus.EMBEDDING},
        PipelineStatus.EMBEDDING,
    )
    if claim is None:
        return SKIPPED
    if claim.version.tags_confirmed_at is None:
        raise EmbeddingError("tags must be confirmed before embedding")
    async with (
        _held(sm, workspace_id, claim),
        _step(sm, workspace_id, claim, "embed", PipelineStatus.EMBEDDING) as step_id,
    ):
        await _embed(sm, workspace_id, claim, step_id, embedder)
    return DONE


async def _embed(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    claim: Claim,
    step_id: uuid.UUID,
    embedder: Embedder,
) -> None:
    """The saved vectors are this step's own bookmark: only missing ones are made (runs.md #3)."""
    version, document, version_id = claim.version, claim.document, claim.version.id

    # 1. Headers from confirmed tags; full-text vectors; reuse unchanged embeddings.
    async with _tx(sm, workspace_id) as session:
        await _locked_with_lease(session, version_id, claim.run_id)
        workspace = await session.get_one(Workspace, workspace_id)
        model = workspace.active_embedding_model or embedder.model_key
        if model != embedder.model_key:
            raise EmbeddingError(
                f"workspace searches with {model} but the configured embedder is "
                f"{embedder.model_key}; re-embed with that model first (embeddings.md #2)"
            )
        tree = await load_tree(session)
        sections = {
            s.id: s
            for s in await session.scalars(select(Section).where(Section.version_id == version_id))
        }
        chunks = list(
            await session.scalars(
                select(Chunk).where(Chunk.version_id == version_id).order_by(Chunk.ordinal)
            )
        )
        for chunk in chunks:
            section = sections[chunk.section_id]
            code = section.jurisdiction_code or version.jurisdiction_code
            scope = section.scope if section.scope is not None else version.scope
            chunk.context_header = context_header(
                document_title=document.title,
                heading_path=section.heading_path,
                jurisdiction=tree.label(code) if code else None,
                scope=scope,
                effective_from=version.effective_from,
                effective_to=version.effective_to,
            )
            chunk.content_hash = content_hash(chunk.context_header, chunk.text)
            chunk.jurisdiction_code = code
            chunk.scope = scope
            chunk.topic_id = section.topic_id or version.topic_id
            chunk.effective_from = version.effective_from
            chunk.effective_to = version.effective_to
            chunk.version_status = version.status
        await session.flush()
        await session.execute(
            text(
                "UPDATE chunks SET tsv = to_tsvector(ts_config, context_header || ' ' || text) "
                "WHERE version_id = :v"
            ),
            {"v": version_id},
        )
        # Drop this version's embeddings whose text changed (e.g. tags edited).
        await session.execute(
            text(
                "DELETE FROM chunk_embeddings e USING chunks c WHERE e.chunk_id = c.id "
                "AND c.version_id = :v AND e.model = :m AND e.content_hash <> c.content_hash"
            ),
            {"v": version_id, "m": model},
        )
        # Reuse an identical embedding from anywhere in this workspace (embeddings.md #7).
        copied = await session.execute(
            text("""
                INSERT INTO chunk_embeddings (chunk_id, workspace_id, model, dims, embedding,
                                              content_hash)
                SELECT c.id, c.workspace_id, :m, prev.dims, prev.embedding, c.content_hash
                FROM chunks c
                JOIN LATERAL (
                    SELECT e.dims, e.embedding FROM chunk_embeddings e
                    WHERE e.workspace_id = c.workspace_id AND e.model = :m
                      AND e.content_hash = c.content_hash
                    LIMIT 1
                ) prev ON true
                WHERE c.version_id = :v
                ON CONFLICT (chunk_id, model) DO NOTHING
            """),
            {"v": version_id, "m": model},
        )
        have = set(
            (
                await session.scalars(
                    select(ChunkEmbedding.chunk_id)
                    .join(Chunk, Chunk.id == ChunkEmbedding.chunk_id)
                    .where(Chunk.version_id == version_id, ChunkEmbedding.model == model)
                )
            ).all()
        )
        todo = [
            (c.id, c.content_hash, embedded_text(c.context_header, c.text))
            for c in chunks
            if c.id not in have
        ]
        reused = len(chunks) - len(todo)
        copies = copied.rowcount if isinstance(copied, CursorResult) else 0
        # Not copied from another text just now, so left by an earlier attempt or indexing.
        counts = {"model": model, "chunks": len(chunks), "copied": copies}
        counts |= {"already_saved": reused - copies, "embedded": 0}
        await logbook.progress(session, step_id, counts)

    # 2. Embed what's missing, outside any transaction, and save each batch at once.
    stmt = insert(ChunkEmbedding).values(
        chunk_id=bindparam("chunk_id"),
        workspace_id=workspace_id,
        model=model,
        dims=embedder.dims,
        embedding=bindparam("embedding", type_=Vector()),
        content_hash=bindparam("content_hash"),
    )
    for start in range(0, len(todo), EMBED_BATCH):
        batch = todo[start : start + EMBED_BATCH]
        vectors = await embedder.embed([t for _, _, t in batch], InputType.DOCUMENT)
        rows = [
            {"chunk_id": cid, "embedding": vec, "content_hash": h}
            for (cid, h, _), vec in zip(batch, vectors, strict=True)
        ]
        counts["embedded"] = start + len(batch)
        async with _tx(sm, workspace_id) as session:
            await _locked_with_lease(session, version_id, claim.run_id)
            await session.execute(stmt, rows)
            await logbook.progress(session, step_id, counts)

    # 3. Ready only if every chunk has an embedding (embeddings.md #9).
    async with _tx(sm, workspace_id) as session:
        v = await _locked_with_lease(session, version_id, claim.run_id)
        missing = await session.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(
                Chunk.version_id == version_id,
                ~select(ChunkEmbedding.chunk_id)
                .where(ChunkEmbedding.chunk_id == Chunk.id, ChunkEmbedding.model == model)
                .exists(),
            )
        )
        if missing:
            raise EmbeddingError(f"{missing} chunks still have no {model} embedding")
        v.parse_report = {
            **v.parse_report,
            "embedding": {"model": model, "embedded": len(todo), "reused": reused},
        }
        v.pipeline_status = PipelineStatus.READY
        _release(v)
        await logbook.finish(session, step_id, counts)


# --- failures ------------------------------------------------------------------------------


async def wait_for_retry(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
    delay_seconds: float,
) -> None:
    """Let the planned retry claim the version, and keep the stalled-work check away until then."""
    async with _tx(sm, workspace_id) as session:
        version = await _lock(session, version_id, skip_locked=False)
        if version is not None and version.pipeline_status in UNFINISHED:
            version.pipeline_run_id = None
            version.pipeline_lease_until = leases.pickup_deadline(delay_seconds)


async def claim_stalled(
    sm: async_sessionmaker[AsyncSession], limit: int = 100
) -> list[tuple[uuid.UUID, uuid.UUID, str]]:
    """Unfinished versions nobody works on, as (workspace, version, "ingest" | "embed") for the
    caller to queue. Each is then left alone for a while (runs.md #1, #8, #9)."""
    async with sm() as session, session.begin():
        found = (
            await session.execute(
                text("SELECT workspace_id, version_id FROM app_stalled_versions(:n)"), {"n": limit}
            )
        ).all()
    out: list[tuple[uuid.UUID, uuid.UUID, str]] = []
    for workspace_id, version_id in found:
        async with _tx(sm, workspace_id) as session:
            version = await _lock(session, version_id, skip_locked=True)
            if version is None or not version.stalled:
                continue  # someone was faster
            version.pipeline_run_id = None
            version.pipeline_lease_until = leases.pickup_deadline()
            embedding = version.pipeline_status is PipelineStatus.EMBEDDING
            await logbook.close_interrupted(session, version_id)
        out.append((workspace_id, version_id, "embed" if embedding else "ingest"))
    return out


async def record_failure(
    sm: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
    *,
    task_name: str,
    error: str,
    attempts: int,
) -> None:
    """Dead-letter (ingestion.md #6): visible on the version, listed, retryable."""
    async with _tx(sm, workspace_id) as session:
        version = await _lock(session, version_id, skip_locked=False)
        if version is not None and version.status is VersionStatus.DRAFT:
            version.pipeline_status = PipelineStatus.FAILED
            version.pipeline_error = error[:2000]
            _release(version)
        session.add(
            JobFailure(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                task_name=task_name,
                version_id=version_id if version is not None else None,
                error=error[:4000],
                attempts=attempts,
                payload={"version_id": str(version_id)},
            )
        )


def backoff_seconds(attempt: int, base: float = 10.0, cap: float = 600.0) -> float:
    return min(cap, base * math.pow(2, attempt))
