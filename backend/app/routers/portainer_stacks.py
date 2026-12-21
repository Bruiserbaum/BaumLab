"""Portainer stacks page: list, inspect (environment variables, compose file) and redeploy.

Admin only: environment variables usually hold secrets, and a redeploy recreates containers.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..services import portainer_stacks as ps
from ..services.permissions import require_area

router = APIRouter(prefix="/api/portainer/stacks", tags=["portainer-stacks"], dependencies=[Depends(require_area("docker"))])


class RedeployIn(BaseModel):
    connection: str
    stack_id: int
    pull_image: bool = False
    prune: bool = False


@router.get("")
async def list_stacks():
    return await ps.list_stacks()


@router.get("/detail")
async def stack_detail(connection: str, stack_id: int):
    try:
        return await ps.stack_detail(connection, stack_id)
    except ps.StackError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/redeploy")
async def redeploy(body: RedeployIn):
    try:
        return await ps.start_redeploy(body.connection, body.stack_id, body.pull_image, body.prune)
    except ps.StackError as e:
        raise HTTPException(status_code=409 if "already" in str(e) or "stopped" in str(e) else 502, detail=str(e))


@router.get("/jobs")
def redeploy_jobs():
    return ps.jobs()
