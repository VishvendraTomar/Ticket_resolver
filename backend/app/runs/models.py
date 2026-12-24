"""Logbook tables. Constraints and RLS policies live in migration 0004."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models import Base, CreatedAt, UUIDPk


class StepStatus(StrEnum):
    RUNNING = "running"
    DONE = "done"
    DEGRADED = "degraded"  # finished without something optional, e.g. no tag suggestions
    FAILED = "failed"
    INTERRUPTED = "interrupted"  # the worker stopped without a word


class ErrorKind(StrEnum):
    TEMPORARY = "temporary"  # worth retrying as it is
    PERMANENT = "permanent"  # the same input would fail again


class Run(UUIDPk, CreatedAt, Base):
    """One trip along the document line or the question line."""

    __tablename__ = "runs"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    # Exactly one of the two.
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document_versions.id"))
    question_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("questions.id"))


class RunStep(UUIDPk, Base):
    """One attempt at one step."""

    __tablename__ = "run_steps"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    step: Mapped[str] = mapped_column(String(50))
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    # What the step worked from. A result is only reused for the same fingerprint.
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    # Kept only while a later step may need it. Can be large: never load it for a screen.
    output: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # counts and names
    error_kind: Mapped[str | None] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
