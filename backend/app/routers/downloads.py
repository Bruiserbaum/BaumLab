from fastapi import APIRouter, Depends

from ..services import downloads
from ..services.auth import get_current_user

router = APIRouter(prefix="/api/downloads", tags=["downloads"], dependencies=[Depends(get_current_user)])


@router.get("")
async def list_downloads(refresh: bool = False):
    """Latest installer of the BaumLab Suite and each app it manages (cached 15 minutes)."""
    return await downloads.catalog(refresh)
