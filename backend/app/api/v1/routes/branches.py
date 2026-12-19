"""Branches (ORG-03)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import scoped_service
from app.core.permissions import P
from app.models import Branch
from app.schemas.common import Page, PageParams
from app.schemas.organization import (
    BranchCreateRequest,
    BranchListParams,
    BranchResponse,
    BranchUpdateRequest,
)
from app.services.organization import BranchService

router = APIRouter(prefix="/branches", tags=["branches"])

reader = scoped_service(BranchService, P.BRANCHES_READ)
manager = scoped_service(BranchService, P.BRANCHES_MANAGE)


async def _view(service: BranchService, branches: list[Branch]) -> list[BranchResponse]:
    counts = await service.counts([b.id for b in branches])
    out = []
    for b in branches:
        employees, teams = counts.get(b.id, (0, 0))
        item = BranchResponse.model_validate(b)
        out.append(item.model_copy(update={"employee_count": employees, "team_count": teams}))
    return out


@router.get("", response_model=Page[BranchResponse])
async def list_branches(
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=100),
    filters: BranchListParams = Depends(),
    service: BranchService = Depends(reader),
) -> Page[BranchResponse]:
    result = await service.list(PageParams(page=page, page_size=page_size), filters)
    return Page[BranchResponse](
        items=await _view(service, result.items),
        total=result.total,
        page=result.page,
        page_size=result.page_size,
    )


@router.post("", response_model=BranchResponse, status_code=status.HTTP_201_CREATED)
async def create_branch(
    body: BranchCreateRequest, service: BranchService = Depends(manager)
) -> BranchResponse:
    return (await _view(service, [await service.create(body)]))[0]


@router.get("/{branch_id}", response_model=BranchResponse)
async def get_branch(
    branch_id: uuid.UUID, service: BranchService = Depends(reader)
) -> BranchResponse:
    return (await _view(service, [await service.get(branch_id)]))[0]


@router.patch("/{branch_id}", response_model=BranchResponse)
async def update_branch(
    branch_id: uuid.UUID, body: BranchUpdateRequest, service: BranchService = Depends(manager)
) -> BranchResponse:
    return (await _view(service, [await service.update(branch_id, body)]))[0]


@router.delete("/{branch_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_branch(
    branch_id: uuid.UUID, service: BranchService = Depends(manager)
) -> Response:
    """Soft-delete. Refused while employees or active teams belong to the branch."""
    await service.delete(branch_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
