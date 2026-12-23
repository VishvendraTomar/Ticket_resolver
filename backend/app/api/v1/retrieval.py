"""Route: find the policy text that applies to a requester. Logic lives in app/retrieval."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.providers.embeddings import get_embedder
from app.providers.embeddings.base import Embedder
from app.providers.llm import get_llm
from app.providers.llm.base import LLM
from app.providers.reranker import get_reranker
from app.providers.reranker.base import Reranker
from app.retrieval import service
from app.retrieval.schemas import RetrieveIn, RetrieveOut
from app.tenancy.deps import Access, SessionDep

router = APIRouter(prefix="/workspaces/{workspace_id}")


@router.post("/retrieve", response_model=RetrieveOut, tags=["retrieval"])
async def retrieve(
    body: RetrieveIn,
    session: SessionDep,
    access: Access,
    embedder: Annotated[Embedder, Depends(get_embedder)],
    llm: Annotated[LLM, Depends(get_llm)],
    reranker: Annotated[Reranker | None, Depends(get_reranker)],
) -> RetrieveOut:
    return await service.retrieve(session, access, embedder, llm, reranker, body)
