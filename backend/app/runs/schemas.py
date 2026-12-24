"""API schemas for the logbook."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.runs.models import ErrorKind, StepStatus


class StepOut(BaseModel):
    """One attempt at one step."""

    model_config = ConfigDict(from_attributes=True)

    step: str  # documents: read, split, tag, embed; questions: filter, translate, search, ...
    attempt: int
    status: StepStatus
    summary: dict[str, Any]
    error_kind: ErrorKind | None
    error: str | None
    started_at: datetime
    finished_at: datetime | None
