"""Write and read the logbook. docs/failure-modes/runs.md.

Callers own the transaction, so a step's result and its "done" are saved together.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.runs.models import ErrorKind, Run, RunStep, StepStatus


def fingerprint(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()


def _of(version_id: uuid.UUID | None, question_id: uuid.UUID | None) -> ColumnElement[bool]:
    if version_id is not None:
        return Run.version_id == version_id
    return Run.question_id == question_id


async def open_run(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    version_id: uuid.UUID | None = None,
    question_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """The subject's run. Whatever is still "running" in it belonged to a worker that stopped."""
    await session.execute(
        insert(Run)
        .values(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            version_id=version_id,
            question_id=question_id,
        )
        .on_conflict_do_nothing()
    )
    await close_interrupted(session, version_id=version_id, question_id=question_id)
    return (await session.scalars(select(Run.id).where(_of(version_id, question_id)))).one()


async def close_interrupted(
    session: AsyncSession,
    *,
    version_id: uuid.UUID | None = None,
    question_id: uuid.UUID | None = None,
) -> None:
    """Call only when no worker holds the subject any more."""
    run = select(Run.id).where(_of(version_id, question_id)).scalar_subquery()
    await session.execute(
        update(RunStep)
        .where(RunStep.run_id == run, RunStep.status == StepStatus.RUNNING)
        .values(status=StepStatus.INTERRUPTED, finished_at=func.now())
    )


async def _attempts(session: AsyncSession, run_id: uuid.UUID, step: str) -> list[RunStep]:
    """Newest first."""
    stmt = select(RunStep).where(RunStep.run_id == run_id, RunStep.step == step)
    return list(await session.scalars(stmt.order_by(RunStep.attempt.desc())))


async def reusable(session: AsyncSession, run_id: uuid.UUID, step: str, key: str) -> RunStep | None:
    """The last attempt, if it finished and worked from the same input."""
    attempts = await _attempts(session, run_id, step)
    if attempts and attempts[0].status == StepStatus.DONE and attempts[0].fingerprint == key:
        return attempts[0]
    return None


async def saved_output(session: AsyncSession, run_id: uuid.UUID, step: str, key: str) -> Any | None:
    done = await reusable(session, run_id, step, key)
    if done is None:
        return None
    return await session.scalar(select(RunStep.output).where(RunStep.id == done.id))


async def start(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    step: str,
    key: str | None = None,
) -> tuple[uuid.UUID, int]:
    """Returns the new attempt's id, and how many attempts just before it were interrupted."""
    attempts = await _attempts(session, run_id, step)
    interrupted = 0
    for a in attempts:
        if a.status != StepStatus.INTERRUPTED:
            break
        interrupted += 1
    row = RunStep(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        run_id=run_id,
        step=step,
        attempt=attempts[0].attempt + 1 if attempts else 1,
        status=StepStatus.RUNNING,
        fingerprint=key,
        summary={},
    )
    session.add(row)
    await session.flush()
    return row.id, interrupted


async def progress(session: AsyncSession, step_id: uuid.UUID, summary: dict[str, Any]) -> None:
    await session.execute(update(RunStep).where(RunStep.id == step_id).values(summary=summary))


async def finish(
    session: AsyncSession,
    step_id: uuid.UUID,
    summary: dict[str, Any],
    *,
    output: Any | None = None,
    degraded: bool = False,
) -> None:
    await session.execute(
        update(RunStep)
        .where(RunStep.id == step_id)
        .values(
            status=StepStatus.DEGRADED if degraded else StepStatus.DONE,
            summary=summary,
            output=output,
            finished_at=func.clock_timestamp(),
        )
    )


async def fail(session: AsyncSession, step_id: uuid.UUID, kind: ErrorKind, error: str) -> None:
    await session.execute(
        update(RunStep)
        .where(RunStep.id == step_id)
        .values(
            status=StepStatus.FAILED,
            error_kind=kind,
            error=error[:4000],
            finished_at=func.clock_timestamp(),
        )
    )


async def drop_outputs(session: AsyncSession, run_id: uuid.UUID) -> None:
    """Once no later step can need them."""
    await session.execute(
        update(RunStep)
        .where(RunStep.run_id == run_id, RunStep.output.is_not(None))
        .values(output=None)
    )


async def drop_outputs_of(session: AsyncSession, question_id: uuid.UUID) -> None:
    run = await session.scalar(select(Run.id).where(Run.question_id == question_id))
    if run is not None:
        await drop_outputs(session, run)


async def last_output(session: AsyncSession, step: str, *, question_id: uuid.UUID) -> Any | None:
    stmt = (
        select(RunStep.output)
        .join(Run, Run.id == RunStep.run_id)
        .where(Run.question_id == question_id, RunStep.step == step)
    )
    return await session.scalar(stmt.order_by(RunStep.attempt.desc()).limit(1))


async def list_steps(
    session: AsyncSession,
    *,
    version_id: uuid.UUID | None = None,
    question_id: uuid.UUID | None = None,
) -> list[RunStep]:
    """Oldest first."""
    stmt = (
        select(RunStep)
        .join(Run, Run.id == RunStep.run_id)
        .where(_of(version_id, question_id))
        .order_by(RunStep.started_at, RunStep.attempt)
    )
    return list(await session.scalars(stmt))
