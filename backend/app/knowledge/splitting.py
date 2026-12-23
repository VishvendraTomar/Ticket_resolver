"""Mixed-place sections: find them, and split one the way an editor says.
docs/failure-modes/tagging.md #10-#12, ADR-0010. Callers own the transaction.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound, Unprocessable
from app.ingestion.chunking import chunk_section
from app.ingestion.header import content_hash
from app.ingestion.places import Label, PlaceNames, Unit, find_labels, join_units, split_units
from app.ingestion.sectioning import SectionDraft
from app.knowledge.jurisdictions import load_tree
from app.knowledge.models import (
    Chunk,
    Document,
    DocumentVersion,
    PipelineStatus,
    Section,
    SectionRef,
    VersionStatus,
)
from app.knowledge.schemas import SplitIn
from app.providers.parser.base import Block, BlockKind
from app.tenancy.service import WorkspaceAccess, record_audit


async def place_labels(
    session: AsyncSession, version: DocumentVersion, sections: list[Section]
) -> dict[uuid.UUID, list[Label]]:
    """Places each section names besides its own tag (the suggested tag until one is confirmed)."""
    tree = await load_tree(session)
    document = await session.get_one(Document, version.document_id)
    names = PlaceNames(tree.names, document.language)
    suggested = version.tag_suggestions if version.tags_confirmed_at is None else {}
    default = version.jurisdiction_code or suggested.get("version", {}).get("jurisdiction")
    by_section = suggested.get("sections", {})
    found: dict[uuid.UUID, list[Label]] = {}
    for s in sections:
        own = s.jurisdiction_code or by_section.get(str(s.id), {}).get("jurisdiction")
        labels = find_labels(names, s.title, s.text, tree.chain(own or default or "GLOBAL"))
        if labels:
            found[s.id] = labels
    return found


def _blocks(units: list[Unit]) -> list[Block]:
    blocks: list[Block] = []
    for text in join_units(units).split("\n\n"):
        if text.startswith("|"):
            blocks.append(Block(BlockKind.TABLE, text))
        elif text.startswith("- "):
            blocks.append(Block(BlockKind.LIST_ITEM, text[2:]))
        else:
            blocks.append(Block(BlockKind.PARAGRAPH, text))
    return blocks


def _check_parts(parts: list[list[int]], units: list[Unit]) -> None:
    placed = {i for part in parts for i in part}
    if unknown := placed - set(range(len(units))):
        raise Unprocessable(f"This section has no piece {min(unknown) + 1}")
    if missing := sorted(set(range(len(units))) - placed):
        raise Unprocessable(
            "Every row and paragraph needs a place; not placed: "
            + "; ".join(f"\u201c{units[i].text[:60]}\u201d" for i in missing[:5])
        )


async def _make_room(session: AsyncSession, model: Any, version_id: uuid.UUID, after: int, by: int):  # type: ignore[no-untyped-def]
    """Shift later ordinals. In two steps, because uniqueness is checked row by row."""
    mine = model.version_id == version_id
    options = {"synchronize_session": False}
    await session.execute(
        update(model).where(mine, model.ordinal > after).values(ordinal=-(model.ordinal + by)),
        execution_options=options,
    )
    await session.execute(
        update(model).where(mine, model.ordinal < 0).values(ordinal=-model.ordinal),
        execution_options=options,
    )


async def split_section(
    session: AsyncSession,
    access: WorkspaceAccess,
    version: DocumentVersion,
    section_id: uuid.UUID,
    body: SplitIn,
) -> None:
    """Replace one section with one per place. `version` is locked by the caller."""
    if version.status is not VersionStatus.DRAFT:
        raise Conflict("Only drafts can be split; upload a new version")
    if version.pipeline_status not in (PipelineStatus.AWAITING_REVIEW, PipelineStatus.READY):
        raise Conflict(f"The version is still being processed ({version.pipeline_status})")
    section = await session.scalar(
        select(Section).where(Section.id == section_id, Section.version_id == version.id)
    )
    if section is None:
        raise NotFound("Section not found")
    tree = await load_tree(session)
    codes = [p.jurisdiction_code for p in body.parts]
    if len(set(codes)) != len(codes):
        raise Unprocessable("Each place can have only one part")
    for code in codes:
        if code is not None and code not in tree:
            raise Unprocessable(f"Unknown jurisdiction {code!r}")
    units = split_units(section.text)
    _check_parts([p.units for p in body.parts], units)

    drafts = [
        SectionDraft(
            section.heading_path,
            section.title,
            section.clause_number,
            _blocks([units[i] for i in sorted(set(p.units))]),
        )
        for p in body.parts
    ]
    chunk_drafts = [chunk_section(d)[0] for d in drafts]
    old_chunks = (
        await session.scalars(
            select(Chunk).where(Chunk.section_id == section.id).order_by(Chunk.ordinal)
        )
    ).all()
    refs = (
        await session.scalars(select(SectionRef).where(SectionRef.from_section_id == section.id))
    ).all()
    incoming = select(SectionRef.id).where(SectionRef.to_section_id == section.id)
    incoming_ids = list(await session.scalars(incoming))
    first_chunk = old_chunks[0]
    ordinal, page_start = section.ordinal, section.page_start
    ref_rows = [(r.target_text, r.to_section_id) for r in refs]
    chunk_ordinal, ts_config = first_chunk.ordinal, first_chunk.ts_config
    last_chunk = old_chunks[-1].ordinal

    # Until now these tags were confirmed by a person; they prefill the next confirmation.
    suggestions = _tags_as_suggestions(version, await _all_sections(session, version))
    own = suggestions["sections"].pop(str(section.id), {})

    await session.execute(delete(Section).where(Section.id == section.id))
    for row in list(session):  # ordinals change below, behind the ORM's back
        if isinstance(row, Section | Chunk | SectionRef):
            session.expunge(row)
    added = sum(len(c) for c in chunk_drafts) - len(old_chunks)
    await _make_room(session, Section, version.id, ordinal, len(drafts) - 1)
    # Chunk count can shrink; only shift when it grows (gaps in ordinals are harmless).
    if added > 0:
        await _make_room(session, Chunk, version.id, last_chunk, added)

    general: uuid.UUID | None = None
    for i, (part, draft, chunks) in enumerate(zip(body.parts, drafts, chunk_drafts, strict=True)):
        new_id = uuid.uuid4()
        if part.jurisdiction_code is None:
            general = new_id
        session.add(
            Section(
                id=new_id,
                workspace_id=version.workspace_id,
                version_id=version.id,
                ordinal=ordinal + i,
                heading_path=draft.heading_path,
                clause_number=draft.clause_number,
                title=draft.title,
                text=draft.text,
                token_count=draft.token_count,
                has_table=draft.has_table,
                page_start=page_start,
            )
        )
        await session.flush()
        tags = {k: v for k, v in own.items() if k != "jurisdiction"}
        # A part for "everyone" keeps the section's own tag, if it had one.
        if code := part.jurisdiction_code or own.get("jurisdiction"):
            tags["jurisdiction"] = code
        if tags:
            suggestions["sections"][str(new_id)] = tags
        for chunk in chunks:
            session.add(
                Chunk(
                    id=uuid.uuid4(),
                    workspace_id=version.workspace_id,
                    version_id=version.id,
                    section_id=new_id,
                    ordinal=chunk_ordinal,
                    text=chunk.text,
                    context_header="",
                    content_hash=content_hash("", chunk.text),
                    token_count=chunk.token_count,
                    ts_config=ts_config,
                    document_id=version.document_id,
                    version_status=VersionStatus.DRAFT,
                    scope={},
                )
            )
            chunk_ordinal += 1
        for target, to in ref_rows:
            session.add(
                SectionRef(
                    id=uuid.uuid4(),
                    workspace_id=version.workspace_id,
                    version_id=version.id,
                    from_section_id=new_id,
                    target_text=target,
                    to_section_id=to,
                )
            )
    if general is not None and incoming_ids:
        # "See section 3" can only follow to the part for everyone.
        await session.flush()
        await session.execute(
            update(SectionRef).where(SectionRef.id.in_(incoming_ids)).values(to_section_id=general)
        )

    report = dict(version.parse_report)
    report["sections"] = report.get("sections", 0) + len(drafts) - 1
    report["chunks"] = report.get("chunks", 0) + added
    version.parse_report = report
    version.tag_suggestions = suggestions
    version.tags_confirmed_at = None
    version.pipeline_status = PipelineStatus.AWAITING_REVIEW
    await session.flush()
    await record_audit(
        session,
        access.workspace_id,
        access.user.id,
        "version.section_split",
        "document_version",
        version.id,
        {"section": ordinal + 1, "places": [c or "everyone" for c in codes]},
    )


async def _all_sections(session: AsyncSession, version: DocumentVersion) -> list[Section]:
    return list(await session.scalars(select(Section).where(Section.version_id == version.id)))


def _tags_as_suggestions(version: DocumentVersion, sections: list[Section]) -> dict[str, Any]:
    if version.tags_confirmed_at is None:
        kept = dict(version.tag_suggestions)
        return {**kept, "sections": dict(kept.get("sections", {}))}

    def tags(row: DocumentVersion | Section) -> dict[str, Any]:
        values = {
            "jurisdiction": row.jurisdiction_code,
            "scope": row.scope,
            "topic_id": str(row.topic_id) if row.topic_id else None,
        }
        return {k: v for k, v in values.items() if v is not None}

    return {
        "status": "confirmed_before",
        "version": tags(version),
        "sections": {str(s.id): t for s in sections if (t := tags(s))},
    }
