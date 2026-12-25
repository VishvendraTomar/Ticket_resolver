"""The golden set: questions with known right results. docs/failure-modes/evaluation.md."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

ASKED_ON = date(2026, 12, 1)  # for cases without a date of their own (#7)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rule(Strict):
    doc: str  # file key, e.g. "de-leave"
    quote: str  # a sentence or part of one that only this rule has


class Never(Strict):
    """Text that must not come back: a whole document, or one sentence of it."""

    doc: str
    quote: str | None = None


class Case(Strict):
    id: str
    kind: str
    question: str
    place: str | None = None  # "DE", or "DE-BY" for a state
    worker_type: str | None = None
    on: date = ASKED_ON
    rules: list[Rule] | None = None  # all must come back; [] = nothing covers this
    ask: list[str] = []  # facts we must ask for instead
    never: list[Never] = []
    note: str | None = None

    @model_validator(mode="after")
    def _one_expectation(self) -> Case:
        if (self.rules is None) == (not self.ask):
            raise ValueError(f"{self.id}: give either rules or ask")
        return self

    @property
    def requester(self) -> dict[str, Any]:
        out: dict[str, Any] = {"event_date": self.on.isoformat()}
        if self.place:
            out["state" if "-" in self.place else "country"] = self.place
        if self.worker_type:
            out["scope"] = {"worker_type": self.worker_type}
        return out


def load(path: Path) -> list[Case]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Case.model_validate_json(line) for line in lines if line.strip()]


def fingerprint(path: Path) -> str:
    text = "\n".join(path.read_text(encoding="utf-8").splitlines())  # same on Windows
    return hashlib.sha256(text.encode()).hexdigest()[:12]
