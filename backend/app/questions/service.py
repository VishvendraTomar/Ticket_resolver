"""Answer a question step by step, and continue it after a failure.

docs/failure-modes/runs.md #14-#26, ADR-0013. No transaction is open while a model is working.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, func, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.db import set_context
from app.core.errors import Conflict, DomainError, NotFound
from app.ingestion.leases import LEASE, pickup_deadline
from app.providers.embeddings.base import Embedder, InputType
from app.providers.llm.base import LLM
from app.providers.reranker.base import Reranker
from app.questions.models import Question, QuestionStatus
from app.questions.schemas import QuestionDetail, QuestionOut
from app.retrieval import service as retrieval
from app.retrieval import translate
from app.retrieval.fusion import SearchText
from app.retrieval.schemas import Hit, RetrieveIn, RetrieveOut
from app.runs import service as logbook
from app.runs.failures import LeaseLost, kind_of
from app.runs.models import ErrorKind
from app.runs.schemas import StepOut
from app.tenancy.roles import QUESTION_HANDLERS
from app.tenancy.service import WorkspaceAccess

EMBED_TIMEOUT_SECONDS = 20.0  # someone is waiting; longer than this counts as an outage
MAX_TRIES = 6
RETRY_BASE_SECONDS = 60.0  # then 2, 4, 8 and 16 minutes

log = logging.getLogger(__name__)
Sessions = async_sessionmaker[AsyncSession]
_translations = TypeAdapter(translate.QueryTranslations)


class Paused(DomainError):
    """Not a result: nobody may read it as "no policy covers this" (runs.md #14)."""

    status_code = 503
    code = "paused"


class QuestionFailed(DomainError):
    status_code = 500
    code = "question_failed"


@dataclass(frozen=True)
class Tools:
    embedder: Embedder
    llm: LLM
    reranker: Reranker | None


@dataclass(frozen=True)
class Held:
    """A question this process may work on until its lease ends."""

    sm: Sessions
    workspace_id: uuid.UUID
    question_id: uuid.UUID
    holder: uuid.UUID
    run_id: uuid.UUID
    body: RetrieveIn
    asked_on: date


@asynccontextmanager
async def _tx(sm: Sessions, workspace_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    async with sm() as session, session.begin():
        await set_context(session, workspace_id=workspace_id)
        yield session


# --- Asking and continuing ----------------------------------------------------------------------


async def ask(
    sm: Sessions, workspace_id: uuid.UUID, asked_by: uuid.UUID, body: RetrieveIn, tools: Tools
) -> RetrieveOut:
    today = datetime.now(UTC).date()
    async with _tx(sm, workspace_id) as session:
        # Refuse facts that don't exist before keeping anything.
        await retrieval.understand(session, workspace_id, body, today, tools.embedder.model_key)
        question = Question(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            asked_by=asked_by,
            asked_on=today,
            input=body.model_dump(mode="json"),
            status=QuestionStatus.RUNNING,
            tries=0,
        )
        session.add(question)
        held = await _hold(session, sm, question)
    return await _work(held, tools)


async def continue_for_person(
    sm: Sessions, access: WorkspaceAccess, question_id: uuid.UUID, tools: Tools
) -> RetrieveOut:
    """A finished question returns its result; an unfinished one continues, with fresh tries."""
    async with _tx(sm, access.workspace_id) as session:
        question = await _get(session, question_id, _visible(access), lock=True)
        if question.status == QuestionStatus.DONE:
            result = await _result(session, question)
            if result is None:
                raise Conflict("The question was too old to keep")
            return result
        if question.held:
            raise Conflict("Someone is already working on this question")
        question.tries = 0
        held = await _hold(session, sm, question)
    return await _work(held, tools)


async def continue_by_itself(
    sm: Sessions, workspace_id: uuid.UUID, question_id: uuid.UUID, tools: Tools
) -> str:
    """For the worker. Returns the question's status."""
    async with _tx(sm, workspace_id) as session:
        question = await _get(session, question_id, lock=True)
        unfinished = question.status in (QuestionStatus.RUNNING, QuestionStatus.PAUSED)
        if not unfinished or question.held:
            return question.status
        if question.tries >= MAX_TRIES:  # it never got as far as pausing: the process died
            _stop(question, f"Stopped {question.tries} times without finishing")
            await logbook.close_interrupted(session, question_id=question_id)
            return question.status
        held = await _hold(session, sm, question)
    try:
        await _work(held, tools)
    except Paused:
        return QuestionStatus.PAUSED
    except QuestionFailed:
        return QuestionStatus.FAILED
    except Conflict:
        return "taken over"
    return QuestionStatus.DONE


def _visible(access: WorkspaceAccess) -> ColumnElement[bool]:
    """Questions are private: whoever asked, and the people who handle them (runs.md #27)."""
    if access.role in QUESTION_HANDLERS:
        return true()
    return Question.asked_by == access.user.id


async def _get(
    session: AsyncSession,
    question_id: uuid.UUID,
    *visible: ColumnElement[bool],  # leave out only where no person is asking
    lock: bool = False,
) -> Question:
    stmt = select(Question).where(Question.id == question_id, *visible)
    question = await session.scalar(stmt.with_for_update() if lock else stmt)
    if question is None:
        raise NotFound("Question not found")
    return question


async def _hold(session: AsyncSession, sm: Sessions, question: Question) -> Held:
    question.status = QuestionStatus.RUNNING
    question.held_by = uuid.uuid4()
    question.lease_until = datetime.now(UTC) + LEASE
    question.tries += 1
    question.error = None
    question.finished_at = None
    await session.flush()
    run_id = await logbook.open_run(session, question.workspace_id, question_id=question.id)
    return Held(
        sm=sm,
        workspace_id=question.workspace_id,
        question_id=question.id,
        holder=question.held_by,
        run_id=run_id,
        body=RetrieveIn.model_validate(question.input),
        asked_on=question.asked_on,
    )


def _stop(question: Question, error: str) -> None:
    question.status = QuestionStatus.FAILED
    question.held_by, question.lease_until = None, None
    question.error = error
    question.finished_at = datetime.now(UTC)


async def _locked(session: AsyncSession, held: Held) -> Question:
    """Every write goes through here: only the holder may write. Extends the lease."""
    question = await _get(session, held.question_id, lock=True)
    if question.held_by != held.holder:
        raise LeaseLost(f"question {held.question_id}")
    question.lease_until = datetime.now(UTC) + LEASE
    return question


# --- The steps ----------------------------------------------------------------------------------


@asynccontextmanager
async def _step(held: Held, name: str, key: str) -> AsyncIterator[uuid.UUID]:
    """One attempt in the logbook. The body finishes it in the transaction that saves its result."""
    async with _tx(held.sm, held.workspace_id) as session:
        await _locked(session, held)
        step_id, _ = await logbook.start(session, held.workspace_id, held.run_id, name, key)
    try:
        yield step_id
    except LeaseLost:
        raise
    except Exception as exc:
        try:
            async with _tx(held.sm, held.workspace_id) as session:
                await _locked(session, held)
                # The type only: a message may repeat the question (runs.md #25).
                await logbook.fail(session, step_id, kind_of(exc), type(exc).__name__)
        except LeaseLost as lost:
            raise lost from exc
        except Exception as log_exc:  # the database is down too
            log.warning("step %s not marked as failed: %s", name, type(log_exc).__name__)
        raise


async def _work(held: Held, tools: Tools) -> RetrieveOut:
    try:
        outcome = await _steps(held, tools)
        async with _tx(held.sm, held.workspace_id) as session:
            return await retrieval.show(session, held.question_id, outcome)
    except LeaseLost as exc:
        raise Conflict(
            "This question took too long here and is being continued elsewhere",
            {"question_id": str(held.question_id)},
        ) from exc
    except Exception as exc:
        raise await _set_aside(held, exc) from exc


async def _set_aside(held: Held, exc: Exception) -> DomainError:
    """Pause or stop the question, and say so to whoever asked."""
    details: dict[str, object] = {"question_id": str(held.question_id)}
    paused = kind_of(exc) is ErrorKind.TEMPORARY
    if not paused:
        log.exception("question %s failed", held.question_id)
    try:
        async with _tx(held.sm, held.workspace_id) as session:
            question = await _locked(session, held)
            if paused and question.tries < MAX_TRIES:
                wait = RETRY_BASE_SECONDS * 2 ** (question.tries - 1)
                question.status = QuestionStatus.PAUSED
                question.held_by = None
                question.lease_until = datetime.now(UTC) + timedelta(seconds=wait)
                question.error = type(exc).__name__
            else:
                paused = False
                times = f" (after {question.tries} tries)" if question.tries > 1 else ""
                _stop(question, type(exc).__name__ + times)
    except Exception as save_exc:  # its lease runs out, and the check continues it (runs.md #19)
        log.warning("question %s not set aside: %s", held.question_id, type(save_exc).__name__)
    if paused:
        return Paused(
            "A service we need isn't answering. The question is saved and will be continued.",
            details,
        )
    return QuestionFailed("The question is saved, but it couldn't be finished.", details)


async def _steps(held: Held, tools: Tools) -> retrieval.Outcome:
    settings = get_settings()
    async with _tx(held.sm, held.workspace_id) as session:
        asked = await retrieval.understand(
            session, held.workspace_id, held.body, held.asked_on, tools.embedder.model_key
        )
    if asked.context.country is None:
        return await _finish(held, retrieval.unknown_country(asked))

    applies, scope_key = await _filter(held, asked)
    translate_key = logbook.fingerprint(
        held.body.query,
        applies.languages,
        settings.llm_provider,
        settings.llm_small_model,
        translate.SYSTEM_PROMPT,
    )
    translated = await _translate(held, tools.llm, applies.languages, translate_key)
    queries = retrieval.queries_for(asked, translated)
    search_key = logbook.fingerprint(scope_key, asked.model, queries)
    found = await _search(held, asked, queries, tools.embedder, search_key)

    async with _tx(held.sm, held.workspace_id) as session:
        hits = await retrieval.load(session, asked, found)
    judged = None
    if tools.reranker is not None and hits:
        candidates = retrieval.candidates(hits, held.body.limit)
        judge_key = logbook.fingerprint(
            search_key,
            settings.reranker_provider,
            settings.reranker_model,
            [h.chunk_id for h in candidates],
        )
        judged = await _judge(held, tools.reranker, candidates, judge_key)
    async with _tx(held.sm, held.workspace_id) as session:
        outcome = await retrieval.decide(session, asked, applies, translated, found, hits, judged)
    return await _finish(held, outcome)


async def _saved(held: Held, step: str, key: str) -> object | None:
    async with _tx(held.sm, held.workspace_id) as session:
        return await logbook.saved_output(session, held.run_id, step, key)


async def _filter(held: Held, asked: retrieval.Asked) -> tuple[retrieval.Applies, str]:
    """Always looked at again: this is how we notice that a rule changed (runs.md #16)."""
    async with _tx(held.sm, held.workspace_id) as session:
        await _locked(session, held)
        applies = await retrieval.applies(session, asked)
        key = logbook.fingerprint(
            applies.fingerprint, asked.context.model_dump_json(), asked.fields, asked.glossary
        )
        if not await logbook.reusable(session, held.run_id, "filter", key):
            step_id, _ = await logbook.start(session, held.workspace_id, held.run_id, "filter", key)
            summary = {
                "places": asked.context.chain,
                "event_date": asked.context.event_date.isoformat(),
                "cuts": applies.cuts,
                "chunks": applies.allowed_chunks,
                "without_embedding": applies.chunks_without_embedding,
                "languages": applies.languages,
            }
            await logbook.finish(session, step_id, summary)
    return applies, key


async def _translate(
    held: Held, llm: LLM, languages: Sequence[str], key: str
) -> translate.QueryTranslations:
    saved = await _saved(held, "translate", key)
    if saved is not None:
        return _translations.validate_python(saved)
    async with _step(held, "translate", key) as step_id:
        translated = await translate.translate_query(llm, held.body.query, languages)
        async with _tx(held.sm, held.workspace_id) as session:
            await _locked(session, held)
            await logbook.finish(
                session,
                step_id,
                {
                    "into": sorted(translated.texts),
                    "untranslated": translated.untranslated,
                    "model": translated.model,
                },
                output=_translations.dump_python(translated, mode="json"),
                degraded=bool(translated.untranslated),
            )
    return translated


async def _search(
    held: Held,
    asked: retrieval.Asked,
    queries: list[SearchText],
    embedder: Embedder,
    key: str,
) -> retrieval.Found:
    saved = await _saved(held, "search", key)
    if saved is not None:
        return retrieval.Found.model_validate(saved)
    async with _step(held, "search", key) as step_id:
        async with asyncio.timeout(EMBED_TIMEOUT_SECONDS):
            vectors = await embedder.embed([q.text for q in queries], InputType.QUERY)
        async with _tx(held.sm, held.workspace_id) as session:
            await _locked(session, held)
            found = await retrieval.search(session, asked, queries, vectors)
            await logbook.finish(
                session,
                step_id,
                {
                    "queries": len(found.queries),
                    "found": len(found.ranked),
                    "would_help_to_know": found.clarify,
                    "model": asked.model,
                },
                output=found.model_dump(mode="json"),
            )
    return found


async def _judge(
    held: Held, reranker: Reranker, candidates: list[Hit], key: str
) -> retrieval.Judged | None:
    saved = await _saved(held, "judge", key)
    if saved is not None:
        return retrieval.Judged.model_validate(saved)
    async with _step(held, "judge", key) as step_id:
        judged = await retrieval.judge(reranker, held.body.query, candidates)
        summary: dict[str, object] = {"judged": len(candidates)}
        if judged is not None:
            kept = sum(s >= judged.relevant_from for s in judged.scores.values())
            summary |= {"kept": kept, "model": judged.model}
            summary |= {"tokens_in": judged.input_tokens, "tokens_out": judged.output_tokens}
        async with _tx(held.sm, held.workspace_id) as session:
            await _locked(session, held)
            await logbook.finish(
                session,
                step_id,
                summary,
                output=judged.model_dump(mode="json") if judged else None,
                degraded=judged is None,
            )
    return judged


async def _finish(held: Held, outcome: retrieval.Outcome) -> retrieval.Outcome:
    async with _tx(held.sm, held.workspace_id) as session:
        question = await _locked(session, held)
        question.status = QuestionStatus.DONE
        question.held_by, question.lease_until = None, None
        question.finished_at = datetime.now(UTC)
        await logbook.drop_outputs(session, held.run_id)  # the outcome says it all
        step_id, _ = await logbook.start(session, held.workspace_id, held.run_id, "decide")
        summary = {
            "status": outcome.status,
            "passages": len(outcome.hits),
            "overridden": len(outcome.overridden),
            "ask_for": outcome.clarify,
        }
        await logbook.finish(session, step_id, summary, output=outcome.model_dump(mode="json"))
    return outcome


# --- Looking up ---------------------------------------------------------------------------------


async def _result(session: AsyncSession, question: Question) -> RetrieveOut | None:
    if question.status != QuestionStatus.DONE:
        return None
    saved = await logbook.last_output(session, "decide", question_id=question.id)
    if saved is None:
        return None
    return await retrieval.show(session, question.id, retrieval.Outcome.model_validate(saved))


def _out(question: Question) -> QuestionOut:
    return QuestionOut.model_validate(question, from_attributes=True)


async def list_questions(
    session: AsyncSession, access: WorkspaceAccess, status: QuestionStatus | None, limit: int
) -> list[QuestionOut]:
    """Newest first, only those the caller may see."""
    stmt = select(Question).where(Question.workspace_id == access.workspace_id, _visible(access))
    if status is not None:
        stmt = stmt.where(Question.status == status)
    rows = await session.scalars(stmt.order_by(Question.created_at.desc()).limit(limit))
    return [_out(q) for q in rows]


async def question_detail(
    session: AsyncSession, access: WorkspaceAccess, question_id: uuid.UUID
) -> QuestionDetail:
    question = await _get(session, question_id, _visible(access))
    steps = await logbook.list_steps(session, question_id=question.id)
    return QuestionDetail(
        **_out(question).model_dump(),
        steps=[StepOut.model_validate(s) for s in steps],
        result=await _result(session, question),
    )


# --- Upkeep -------------------------------------------------------------------------------------


async def claim_stalled(sm: Sessions, limit: int = 100) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Unfinished questions whose time is up, for the caller to queue (runs.md #19)."""
    async with sm() as session, session.begin():
        found = await session.execute(
            text("SELECT workspace_id, question_id FROM app_stalled_questions(:n)"), {"n": limit}
        )
        rows = found.all()
    out: list[tuple[uuid.UUID, uuid.UUID]] = []
    for workspace_id, question_id in rows:
        async with _tx(sm, workspace_id) as session:
            stmt = select(Question).where(
                Question.id == question_id,
                Question.status.in_([QuestionStatus.RUNNING, QuestionStatus.PAUSED]),
                func.coalesce(Question.lease_until, func.now() - timedelta(1)) < func.now(),
            )
            question = await session.scalar(stmt.with_for_update(skip_locked=True))
            if question is None:
                continue  # someone was faster
            question.held_by = None
            question.lease_until = pickup_deadline()
        out.append((workspace_id, question_id))
    return out


async def forget_old(sm: Sessions, limit: int = 500) -> int:
    """Remove the content of questions finished too long ago to keep (runs.md #24)."""
    before = datetime.now(UTC) - timedelta(days=get_settings().question_retention_days)
    async with sm() as session, session.begin():
        found = await session.execute(
            text("SELECT workspace_id, question_id FROM app_expired_questions(:b, :n)"),
            {"b": before, "n": limit},
        )
        rows = found.all()
    for workspace_id, question_id in rows:
        async with _tx(sm, workspace_id) as session:
            question = await _get(session, question_id, lock=True)
            if question.status != QuestionStatus.DONE:
                continue  # never what is unresolved
            question.input = None
            await logbook.drop_outputs_of(session, question_id)
    return len(rows)
