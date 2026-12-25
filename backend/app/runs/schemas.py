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


class MapOut(BaseModel):
    """How many runs are where. Per step: status → runs, counting each run's last attempt."""

    hours: int  # the period the counts cover
    documents: dict[str, dict[str, int]]
    questions: dict[str, dict[str, int]]
    waiting_for_review: int  # now, whatever their age
    waiting_for_publishing: int
    passages_by_place: dict[str, int]  # published, by jurisdiction code
