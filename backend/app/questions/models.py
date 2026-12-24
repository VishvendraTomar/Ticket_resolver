"""Questions. Constraints and RLS policies live in migration 0005."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models import Base, CreatedAt, UUIDPk


class QuestionStatus(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"  # a service was down; continues by itself
    DONE = "done"
    FAILED = "failed"  # only a person can continue it


class Question(UUIDPk, CreatedAt, Base):
    __tablename__ = "questions"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    asked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    asked_on: Mapped[date] = mapped_column(Date)  # "today", also when it continues tomorrow
    # The request as received. Removed after QUESTION_RETENTION_DAYS (runs.md #24).
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    status: Mapped[str] = mapped_column(String(20))
    tries: Mapped[int] = mapped_column(Integer, default=0)
    # As for document versions (app/ingestion/leases.py): held until then, or left alone until then.
    held_by: Mapped[uuid.UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def held(self) -> bool:
        return (
            self.held_by is not None
            and self.lease_until is not None
            and self.lease_until > datetime.now(UTC)
        )
