"""API schemas for stored questions."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.questions.models import QuestionStatus
from app.retrieval.schemas import RetrieveIn, RetrieveOut
from app.runs.schemas import StepOut


class QuestionOut(BaseModel):
    id: uuid.UUID
    status: QuestionStatus
    input: RetrieveIn | None  # None once it was too old to keep
    tries: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class QuestionDetail(QuestionOut):
    steps: list[StepOut]
    result: RetrieveOut | None
