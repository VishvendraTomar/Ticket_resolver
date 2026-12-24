"""API schemas for retrieval."""

from __future__ import annotations

import uuid
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field

from app.context.schemas import RequesterContext, RequesterIn
from app.core.schemas import RequestBody
from app.knowledge.models import JurisdictionLevel


class RetrieveIn(RequestBody):
    query: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    requester: RequesterIn = Field(default_factory=RequesterIn)
    limit: int = Field(default=8, ge=1, le=20)


class RetrieveStatus(StrEnum):
    # Text that applies to this person was found. Only when trace.reranked is true was it
    # also judged to help answer the question.
    OK = "ok"
    NEEDS_CONTEXT = "needs_context"
    NO_EVIDENCE = "no_evidence"
    # The judge found an answer only in text another policy replaces. The override may be too
    # broad, so a person must look: never answer from it, never say "no policy covers this".
    ONLY_OVERRIDDEN = "only_overridden"


class LinkedSection(BaseModel):
    """A section this one refers to ("see Annex A"), if it applies to this person too."""

    section_id: uuid.UUID
    target_text: str
    text: str


class Hit(BaseModel):
    chunk_id: uuid.UUID
    text: str
    section_id: uuid.UUID
    section_text: str
    heading_path: list[str]
    clause_number: str | None
    document_id: uuid.UUID
    document_title: str
    version_id: uuid.UUID
    version_number: int
    effective_from: date
    effective_to: date | None
    jurisdiction_code: str
    level: JurisdictionLevel
    scope: dict[str, str]
    topic_id: uuid.UUID | None
    score: float  # fused rank score: orders results, says nothing about answer quality
    relevance: float | None = None  # the reranker's score, when it judged this text
    linked: list[LinkedSection]
    overridden_by_version_id: uuid.UUID | None = None


class RetrieveTrace(BaseModel):
    queries: list[str]  # as asked first, then translations and glossary variants
    # Languages of applicable policies the question couldn't be put into.
    untranslated: list[str] = []
    translation_model: str | None = None
    embedding_model: str
    allowed_chunks: int
    chunks_without_embedding: int
    reranked: bool = False
    reranker_model: str | None = None
    reranker_input_tokens: int = 0
    reranker_output_tokens: int = 0


class RetrieveOut(BaseModel):
    question_id: uuid.UUID  # look it up again: GET /questions/{id}
    status: RetrieveStatus
    context: RequesterContext
    clarify: list[str]  # missing fields that would change the result: "country", "state", ...
    hits: list[Hit]
    overridden: list[Hit]  # applies here, but an in-force policy replaces it
    # The judge found that a replaced rule answers better than any rule in force: the override
    # may be too broad (precedence.md #7). Always false without a judge.
    check_override: bool = False
    trace: RetrieveTrace
