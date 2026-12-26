"""Follow one rule through a finished question: where did it disappear?

RECOVERY.md section 5. Reads what the run saved, so the answer is about that run. Not only for
tests: later an agent can point at the rule they used, and get the same answer.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.knowledge.models import Chunk
from app.retrieval import repo
from app.retrieval.service import Outcome
from app.runs import service as logbook


class Lost(StrEnum):
    """The first stage the rule didn't get through, in order."""

    NOT_WRITTEN = "not written"  # no published policy says it
    NOT_APPLICABLE = "filter"  # wrong tag, or wrong facts about the person
    REPLACED = "override"  # another policy replaces it here
    NOT_FOUND = "search"  # not found, or ranked too low to be judged
    JUDGED_AWAY = "judge"
    CUT_OFF = "below the limit"


async def saved_outcome(session: AsyncSession, question_id: uuid.UUID) -> Outcome | None:
    saved = await logbook.last_output(session, "decide", question_id=question_id)
    return None if saved is None else Outcome.model_validate(saved)


async def lost_at(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    outcome: Outcome,
    passages: Collection[uuid.UUID],
) -> Lost | None:
    """`passages`: the published ones that state the rule; one is enough. None = it was shown."""
    if not passages:
        return Lost.NOT_WRITTEN
    chunks = list(await session.scalars(select(Chunk).where(Chunk.id.in_(passages))))
    shown = [p.chunk_id for p in outcome.hits]
    sections = set(await session.scalars(select(Chunk.section_id).where(Chunk.id.in_(shown))))
    sections |= {link.section_id for p in outcome.hits for link in p.links}
    if any(c.section_id in sections for c in chunks):
        return None

    who = outcome.context
    f = repo.Filter(workspace_id, who.chain, who.event_date, who.scope)
    allowed = set(
        await session.scalars(select(Chunk.id).where(Chunk.id.in_(passages), *repo.allowed(f)))
    )
    chunks = [c for c in chunks if c.id in allowed]
    if not chunks:
        return Lost.NOT_APPLICABLE
    replaced = await repo.overrides(session, f)
    chunks = [
        c for c in chunks if c.topic_id is None or (c.document_id, c.topic_id) not in replaced
    ]
    if not chunks:
        return Lost.REPLACED
    kept = {c.chunk_id: c.kept for c in outcome.considered}
    found = [kept[c.id] for c in chunks if c.id in kept]
    if not found:
        return Lost.NOT_FOUND
    return Lost.JUDGED_AWAY if not any(found) else Lost.CUT_OFF
