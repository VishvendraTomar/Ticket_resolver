"""Kinds of failure (docs/RECOVERY.md section 3)."""

from __future__ import annotations

import math

from sqlalchemy.exc import InterfaceError, OperationalError

from app.providers.embeddings.base import EmbeddingUnavailable
from app.runs.models import ErrorKind

# Worth retrying: provider hiccups and dropped connections. Everything else fails at once.
TRANSIENT = (EmbeddingUnavailable, OperationalError, InterfaceError, ConnectionError, TimeoutError)


class LeaseLost(Exception):
    """Another worker took over; this one's results and errors are discarded."""


def kind_of(exc: Exception) -> ErrorKind:
    return ErrorKind.TEMPORARY if isinstance(exc, TRANSIENT) else ErrorKind.PERMANENT


def backoff_seconds(attempt: int, base: float = 10.0, cap: float = 600.0) -> float:
    return min(cap, base * math.pow(2, attempt))
