"""What is where on the two lines (docs/failure-modes/map.md). Counts only, nothing private."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.runs.schemas import MapOut

HOURS = 24

# The last attempt at each step of each run. A step still "running" after its worker's claim ran
# out isn't running (map.md #1).
_LAST_ATTEMPTS = text("""
    SELECT line, step, status, count(*) FROM (
        SELECT DISTINCT ON (s.run_id, s.step)
            CASE WHEN r.version_id IS NULL THEN 'questions' ELSE 'documents' END AS line,
            s.step,
            CASE WHEN s.status = 'running'
                  AND coalesce(v.pipeline_lease_until, q.lease_until, '-infinity') < now()
                 THEN 'interrupted' ELSE s.status END AS status
        FROM run_steps s
        JOIN runs r ON r.id = s.run_id
        LEFT JOIN document_versions v ON v.id = r.version_id
        LEFT JOIN questions q ON q.id = r.question_id
        WHERE s.workspace_id = :ws AND s.started_at > now() - make_interval(hours => :hours)
        ORDER BY s.run_id, s.step, s.attempt DESC
    ) last GROUP BY line, step, status
""")
_WAITING = text("""
    SELECT count(*) FILTER (WHERE pipeline_status = 'awaiting_review'),
           count(*) FILTER (WHERE pipeline_status = 'ready' AND status = 'draft')
    FROM document_versions WHERE workspace_id = :ws
""")
_KNOWLEDGE = text("""
    SELECT jurisdiction_code, count(*) FROM chunks
    WHERE workspace_id = :ws AND version_status = 'published'
    GROUP BY 1 ORDER BY 2 DESC, 1
""")


async def overview(session: AsyncSession, workspace_id: uuid.UUID) -> MapOut:
    lines: dict[str, dict[str, dict[str, int]]] = {"documents": {}, "questions": {}}
    attempts = await session.execute(_LAST_ATTEMPTS, {"ws": workspace_id, "hours": HOURS})
    for line, step, status, n in attempts.all():
        lines[line].setdefault(step, {})[status] = n
    review, publish = (await session.execute(_WAITING, {"ws": workspace_id})).one()
    places = await session.execute(_KNOWLEDGE, {"ws": workspace_id})
    return MapOut(
        hours=HOURS,
        documents=lines["documents"],
        questions=lines["questions"],
        waiting_for_review=review,
        waiting_for_publishing=publish,
        passages_by_place={code: n for code, n in places.all()},
    )
