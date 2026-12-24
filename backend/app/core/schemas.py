"""Base class for request bodies."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class RequestBody(BaseModel):
    """Refuses unknown fields: a dropped "date" would mean an answer for the wrong day."""

    model_config = ConfigDict(extra="forbid")
