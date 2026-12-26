"""Routes: the live map. Logic: app/runs/overview.py."""

from __future__ import annotations

from fastapi import APIRouter

from app.runs.overview import overview
from app.runs.schemas import MapOut
from app.tenancy.deps import Access, SessionDep

router = APIRouter(prefix="/workspaces/{workspace_id}")


@router.get("/map", response_model=MapOut, tags=["runs"])
async def get_map(session: SessionDep, access: Access) -> MapOut:
    return await overview(session, access.workspace_id)
