"""What we know about the person asking, and how we know it."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field

from app.core.schemas import RequestBody


class ContextSource(StrEnum):
    REQUEST = "request"  # given explicitly by the caller
    DEFAULT = "default"  # nobody told us; a documented default


class RequesterIn(RequestBody):
    """Everything is optional: what's missing is reported, never guessed."""

    country: str | None = Field(default=None, max_length=16, examples=["DE"])
    state: str | None = Field(default=None, max_length=16, examples=["DE-BY"])
    scope: dict[str, str] = Field(default_factory=dict, examples=[{"worker_type": "employee"}])
    event_date: date | None = None


class RequesterContext(BaseModel):
    country: str | None
    state: str | None
    # Most specific first, e.g. DE-BY → DE → EU → GLOBAL. Empty when the country is unknown.
    chain: list[str]
    scope: dict[str, str]
    event_date: date
    event_date_source: ContextSource
