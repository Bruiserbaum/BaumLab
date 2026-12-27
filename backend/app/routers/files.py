"""
File explorer over SSH: browse a Terminal host's files, download one, upload into a folder.
See services/ssh_files.py for how; this maps it to HTTP.
"""
import asyncio
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import Session
from starlette.requests import ClientDisconnect

from ..database import get_session
from ..models.user import User
from ..services import ssh, ssh_files, vault
from ..services.auth import require_admin

# Same gate as the terminal: admins only, and only while the vault's safety checks pass
router = APIRouter(prefix="/api/files", tags=["files"],
                   dependencies=[Depends(require_admin), Depends(vault.require_unlocked)])
download_router = APIRouter()   # authenticated by single-use ticket instead of the bearer header


def _ip(request: Request) -> str:
    return (request.headers.get("x-real-ip") or (request.client.host if request.client else "")).strip()


def _http(e: Exception) -> HTTPException:
    if isinstance(e, ssh_files.FileError):
        return HTTPException(status_code=e.status, detail={"message": str(e), "kind": e.kind} if e.kind else str(e))
    if isinstance(e, ssh.HostKeyChanged):
        return HTTPException(status_code=409, detail={"message": str(e), "kind": "hostkey"})
    return HTTPException(status_code=502, detail=str(e))


ERRORS = (ssh_files.FileError, ssh.SshError)


class OpenIn(BaseModel):
    host_id: int


@router.post("/sessions")
async def open_session(data: OpenIn, request: Request, user: User = Depends(require_admin)):
    try:
        fs, home = await ssh_files.open_session(data.host_id, user.username, _ip(request))
    except ERRORS as e:
        raise _http(e)
    return {"id": fs.id, "host": fs.host_name, "home": home, "max_upload": ssh_files.MAX_UPLOAD}


@router.delete("/sessions/{session_id}")
async def close_session(session_id: str, user: User = Depends(require_admin)):
    try:
        ssh_files.close(ssh_files.get(session_id, user.username))
    except ssh_files.FileError:
        pass     # already gone
    return {"ok": True}


@router.get("/sessions/{session_id}/list")
async def list_folder(session_id: str, path: str, user: User = Depends(require_admin)):
    try:
        return await ssh_files.list_folder(ssh_files.get(session_id, user.username), path)
    except ERRORS as e:
        raise _http(e)


# ── Download ───────────────────────────────────────────────────────────────────

class DownloadIn(BaseModel):
    path: str


@router.post("/sessions/{session_id}/download")
async def prepare_download(session_id: str, data: DownloadIn, user: User = Depends(require_admin)):
    try:
        return await ssh_files.prepare_download(ssh_files.get(session_id, user.username), data.path)
    except ERRORS as e:
        raise _http(e)


class _Download(StreamingResponse):
    """Closes the SSH connection however the response ends, even if it never started."""
    def __init__(self, download: ssh_files.Download, **kwargs):
        super().__init__(download.chunks, **kwargs)
        self._download = download

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await asyncio.shield(self._download.close())


@download_router.get("/api/files/download/{ticket}")
async def download(ticket: str, request: Request):
    try:
        d = await ssh_files.start_download(ticket, _ip(request))
    except ERRORS as e:
        raise _http(e)
    # Always saved, never displayed: a page or SVG from some machine must not run as BaumLab
    headers = {"Content-Disposition": f"attachment; filename*=utf-8''{quote(d.name, safe='')}",
               "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
               "Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    if d.size is not None:
        headers["Content-Length"] = str(d.size)
    return _Download(d, media_type="application/octet-stream", headers=headers)


# ── Upload ─────────────────────────────────────────────────────────────────────

class UploadCheckIn(BaseModel):
    folder: str
    names: list[str] = Field(min_length=1, max_length=500)


@router.post("/sessions/{session_id}/check-upload")
async def check_upload(session_id: str, data: UploadCheckIn, user: User = Depends(require_admin)):
    try:
        return await ssh_files.check_upload(ssh_files.get(session_id, user.username), data.folder, data.names)
    except ERRORS as e:
        raise _http(e)


# The request body is the file itself: a multipart form would be spooled to BaumLab's disk first
@router.put("/upload/{session_id}")
async def upload(session_id: str, folder: str, name: str, request: Request, replace: bool = False,
                 user: User = Depends(require_admin), session: Session = Depends(get_session)):
    actor = user.username
    session.close()      # signed in; don't hold a database connection for as long as the upload takes
    length = request.headers.get("content-length", "")
    expected: Optional[int] = int(length) if length.isdigit() else None
    try:
        return await ssh_files.upload(ssh_files.get(session_id, actor), folder, name, replace,
                                      request.stream(), expected, _ip(request))
    except ERRORS as e:
        raise _http(e)
    except ClientDisconnect:
        raise HTTPException(status_code=400, detail="Upload cancelled")
