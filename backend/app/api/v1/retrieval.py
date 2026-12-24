"""Routes: ask a question, look questions up, continue one. Logic: app/questions, app/retrieval."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.db import get_sessionmaker
from app.providers.embeddings import get_embedder
from app.providers.embeddings.base import Embedder
from app.providers.llm import get_llm
from app.providers.llm.base import LLM
from app.providers.reranker import get_reranker
from app.providers.reranker.base import Reranker
from app.questions import service
from app.questions.models import QuestionStatus
from app.questions.schemas import QuestionDetail, QuestionOut
from app.questions.service import Tools
from app.retrieval.schemas import RetrieveIn, RetrieveOut
from app.tenancy.deps import Access, SessionDep

router = APIRouter(prefix="/workspaces/{workspace_id}")


def get_tools(
    embedder: Annotated[Embedder, Depends(get_embedder)],
    llm: Annotated[LLM, Depends(get_llm)],
    reranker: Annotated[Reranker | None, Depends(get_reranker)],
) -> Tools:
    return Tools(embedder, llm, reranker)


ToolsDep = Annotated[Tools, Depends(get_tools)]


@router.post("/retrieve", response_model=RetrieveOut, tags=["retrieval"])
async def retrieve(
    body: RetrieveIn, session: SessionDep, access: Access, tools: ToolsDep
) -> RetrieveOut:
    await session.commit()  # the models take seconds: don't hold a connection meanwhile
    return await service.ask(get_sessionmaker(), access.workspace_id, access.user.id, body, tools)


@router.get("/questions", response_model=list[QuestionOut], tags=["retrieval"])
async def list_questions(
    session: SessionDep,
    access: Access,
    status: QuestionStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[QuestionOut]:
    return await service.list_questions(session, access.workspace_id, status, limit)


@router.get("/questions/{question_id}", response_model=QuestionDetail, tags=["retrieval"])
async def get_question(
    question_id: uuid.UUID, session: SessionDep, access: Access
) -> QuestionDetail:
    return await service.question_detail(session, question_id)


@router.post("/questions/{question_id}/continue", response_model=RetrieveOut, tags=["retrieval"])
async def continue_question(
    question_id: uuid.UUID, session: SessionDep, access: Access, tools: ToolsDep
) -> RetrieveOut:
    await session.commit()
    return await service.continue_for_person(
        get_sessionmaker(), access.workspace_id, question_id, tools
    )
