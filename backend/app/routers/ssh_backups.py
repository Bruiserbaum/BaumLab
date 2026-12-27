"""Machine backups over SSH (Backups → Machines): CRUD, run, path check, archives and restore."""
import json
import os
import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field as PField
from sqlmodel import Session, select

from ..database import get_session
from ..models.backup import BackupDestination, SshBackup, SshBackupProfile
from ..models.terminal import SshHost
from ..models.user import User
from ..services import backup_docker as dk
from ..services import backup_engine, backup_schedule, proxy_copy, recovery_crypto, ssh_backup, ssh_detect, ssh_profiles
from ..services import backup_storage as st
from ..services.auth import require_admin
from .recovery_kits import _check_connection

router = APIRouter(prefix="/api/backups/ssh", tags=["backups"], dependencies=[Depends(require_admin)])

_ARCHIVE = re.compile(r"^[^/\\]+\.tar\.gz(\.enc)?$")
KIND = ssh_backup.KIND


class ProfileUse(BaseModel):
    profile_id: int
    vars: dict[str, str] = PField(default_factory=dict)


class ProfileIn(BaseModel):
    name: str = PField(min_length=1, max_length=80)
    description: str = PField(default="", max_length=500)
    variables: list[dict] = PField(default_factory=list, max_length=20)
    paths: list[str] = PField(default_factory=list, max_length=100)
    excludes: list[str] = PField(default_factory=list, max_length=100)
    dumps: list[dict] = PField(default_factory=list, max_length=20)
    pre_command: Optional[str] = PField(default=None, max_length=4000)
    post_command: Optional[str] = PField(default=None, max_length=4000)
    after_restore: Optional[str] = PField(default=None, max_length=4000)


class SshBackupIn(BaseModel):
    name: str = PField(min_length=1, max_length=80)
    host_id: int
    profiles: list[ProfileUse] = PField(default_factory=list, max_length=20)
    paths: list[str] = PField(default_factory=list, max_length=100)   # extra paths besides the profiles'
    excludes: list[str] = PField(default_factory=list, max_length=100)
    use_sudo: bool = True
    pre_command: Optional[str] = PField(default=None, max_length=2000)
    post_command: Optional[str] = PField(default=None, max_length=2000)
    system_info: bool = True
    encrypt: bool = True
    destination_id: int
    schedule_cron: Optional[str] = "15 3 * * *"
    retention_days: int = PField(default=30, ge=0, le=3650)
    enabled: bool = True
    service_ids: list[int] = PField(default_factory=list)


class CheckIn(BaseModel):
    host_id: int
    paths: list[str] = PField(min_length=1, max_length=100)
    use_sudo: bool = True


class DetectIn(BaseModel):
    host_id: int
    use_sudo: bool = True


class RestoreIn(BaseModel):
    filename: str
    target: Literal["folder", "original"] = "folder"
    folder: Optional[str] = None
    run_commands: bool = True
    host_id: Optional[int] = None             # another machine to restore onto; default: the one backed up
    passphrase: Optional[str] = None          # only if the archive was encrypted with an older recovery passphrase


class ProxyCopyIn(BaseModel):
    filename: str
    connection: str
    endpoint_id: int
    endpoint_name: str = ""
    http_port: int = PField(8080, ge=1, le=65535)
    https_port: int = PField(8443, ge=1, le=65535)
    admin_port: int = PField(8181, ge=1, le=65535)
    replace: bool = False
    version: Optional[str] = None             # only if the backup doesn't say, or to run a newer one
    passphrase: Optional[str] = None          # only if the archive was encrypted with an older recovery passphrase


def _get(session: Session, model, item_id: int, what: str):
    item = session.get(model, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return item


def _dict(b: SshBackup, session: Session) -> dict:
    host = session.get(SshHost, b.host_id)
    return {
        "id": b.id, "name": b.name, "host_id": b.host_id,
        "host": {"name": host.name, "address": host.address, "username": host.username} if host else None,
        "profiles": ssh_profiles.masked_entries(session, b.profiles),
        "paths": json.loads(b.paths or "[]"), "excludes": json.loads(b.excludes or "[]"),
        "use_sudo": b.use_sudo, "pre_command": b.pre_command, "post_command": b.post_command,
        "system_info": b.system_info, "encrypt": b.encrypt, "destination_id": b.destination_id, "schedule_cron": b.schedule_cron,
        "retention_days": b.retention_days, "enabled": b.enabled, "service_ids": json.loads(b.service_ids or "[]"),
        "last_run_at": b.last_run_at, "last_run_status": b.last_run_status, "last_success_at": b.last_success_at,
        "freshness": backup_schedule.freshness(b.enabled, b.schedule_cron, b.last_run_status, b.last_success_at),
        "next_run": backup_schedule.next_run(KIND, b.id), "running": backup_engine.is_running(KIND, b.id),
    }


def _apply(b: SshBackup, data: SshBackupIn, session: Session):
    _get(session, SshHost, data.host_id, "SSH host")
    _get(session, BackupDestination, data.destination_id, "Destination")
    try:
        paths = ssh_backup.clean_paths(data.paths)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    try:
        entries = ssh_profiles.clean_entries(session, [e.model_dump() for e in data.profiles], b.profiles)
    except ssh_profiles.ProfileError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not paths and not entries:
        raise HTTPException(status_code=422, detail="Pick a profile or add at least one path to back up")
    cron = (data.schedule_cron or "").strip() or None
    if cron:
        try:
            backup_schedule.parse_cron(cron)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    b.name, b.host_id, b.paths = data.name.strip(), data.host_id, json.dumps(paths)
    b.profiles = json.dumps(entries)
    b.excludes = json.dumps([x.strip() for x in data.excludes if x.strip()])
    if data.encrypt and not recovery_crypto.status()["set"]:
        raise HTTPException(status_code=422, detail="Set a recovery passphrase first (Recovery kits tab), or turn off encryption")
    b.use_sudo, b.system_info, b.encrypt = data.use_sudo, data.system_info, data.encrypt
    b.pre_command = (data.pre_command or "").strip() or None
    b.post_command = (data.post_command or "").strip() or None
    b.destination_id, b.schedule_cron, b.retention_days = data.destination_id, cron, data.retention_days
    b.enabled, b.service_ids = data.enabled, json.dumps(data.service_ids)
    try:
        ssh_profiles.plan(b)      # fills every variable in: catches a path that renders to / and the like
    except ssh_profiles.ProfileError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/hosts")
def hosts(session: Session = Depends(get_session)):
    """Terminal hosts a machine backup can use."""
    return [{"id": h.id, "name": h.name, "address": h.address, "port": h.port, "username": h.username,
             "auth_type": h.auth_type, "has_login": h.credential_id is not None, "trusted": bool(h.host_key)}
            for h in session.exec(select(SshHost).order_by(SshHost.name)).all()]


@router.post("/check")
async def check(data: CheckIn, user: User = Depends(require_admin), session: Session = Depends(get_session)):
    _get(session, SshHost, data.host_id, "SSH host")
    try:
        return await ssh_backup.check_paths(data.host_id, data.paths, data.use_sudo, f"{user.username} (backup check)")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except ssh_backup.SshBackupError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/detect")
async def detect(data: DetectIn, user: User = Depends(require_admin), session: Session = Depends(get_session)):
    """Look on the machine for a reverse proxy and suggest what to back up. Read-only."""
    _get(session, SshHost, data.host_id, "SSH host")
    try:
        return await ssh_detect.detect(data.host_id, data.use_sudo, f"{user.username} (backup check)")
    except ssh_backup.SshBackupError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except TimeoutError:
        raise HTTPException(status_code=504, detail="The machine took too long to answer")


@router.get("")
def list_backups(session: Session = Depends(get_session)):
    return [_dict(b, session) for b in session.exec(select(SshBackup).order_by(SshBackup.name)).all()]


@router.post("")
def create(data: SshBackupIn, session: Session = Depends(get_session)):
    b = SshBackup(name="", host_id=data.host_id, destination_id=data.destination_id)
    _apply(b, data, session)
    session.add(b)
    session.commit()
    session.refresh(b)
    backup_schedule.schedule_ssh(b)
    return _dict(b, session)


@router.put("/{backup_id}")
def update(backup_id: int, data: SshBackupIn, session: Session = Depends(get_session)):
    b = _get(session, SshBackup, backup_id, "Machine backup")
    _apply(b, data, session)
    session.add(b)
    session.commit()
    session.refresh(b)
    backup_schedule.schedule_ssh(b)
    return _dict(b, session)


@router.delete("/{backup_id}")
def delete(backup_id: int, session: Session = Depends(get_session)):
    b = _get(session, SshBackup, backup_id, "Machine backup")
    if backup_engine.is_running(KIND, backup_id):
        raise HTTPException(status_code=409, detail="It's running right now — try again when it finishes")
    session.delete(b)
    session.commit()
    backup_schedule.unschedule(KIND, backup_id)
    return {"ok": True}


@router.post("/{backup_id}/run")
def run_now(backup_id: int, session: Session = Depends(get_session)):
    _get(session, SshBackup, backup_id, "Machine backup")
    if backup_engine.is_running(KIND, backup_id):
        raise HTTPException(status_code=409, detail="This backup is already running")
    backup_schedule.run_now(ssh_backup.run_ssh_backup, backup_id)
    return {"status": "started"}


@router.get("/{backup_id}/archives")
def archives(backup_id: int, session: Session = Depends(get_session)):
    b = _get(session, SshBackup, backup_id, "Machine backup")
    dest = _get(session, BackupDestination, b.destination_id, "Destination")
    prefix = dk.safe_name(b.name) + "_"
    stamp = re.compile(r"^\d{8}_\d{6}\.tar\.gz(\.enc)?$")
    try:
        items = st.list_archives(dest)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=f"Listing {dest.name} failed: {e}")
    return [i for i in items if dk.safe_name(i["name"]).startswith(prefix) and stamp.match(dk.safe_name(i["name"])[len(prefix):])]


@router.post("/{backup_id}/restore")
def restore(backup_id: int, data: RestoreIn, session: Session = Depends(get_session)):
    _get(session, SshBackup, backup_id, "Machine backup")
    if not _ARCHIVE.match(data.filename):
        raise HTTPException(status_code=422, detail="Invalid archive name")
    if backup_engine.is_running(KIND, backup_id):
        raise HTTPException(status_code=409, detail="This backup is busy")
    if data.host_id:
        _get(session, SshHost, data.host_id, "SSH host")
    if data.target == "original":
        target = "/"
    else:
        target = os.path.normpath((data.folder or "").strip() or ssh_backup.default_restore_dir())
        if not target.startswith("/") or target == "/":
            raise HTTPException(status_code=422, detail="Restore folder must be an absolute path other than /")
    backup_schedule.run_now(ssh_backup.run_ssh_restore, backup_id, data.filename, target,
                            data.run_commands and data.target == "original", data.host_id, data.passphrase)
    return {"status": "started", "target": target}


# ── The proxy as a Docker container ────────────────────────────────────────────

@router.get("/proxy-copy")
def proxy_copy_status():
    here = proxy_copy.current()
    return {"copy": here, "running": bool(here) and backup_engine.is_running(KIND, here["backup_id"])}


@router.post("/{backup_id}/check-contents")
def check_contents(backup_id: int, session: Session = Depends(get_session)):
    """Download the newest archive and report what's in it."""
    newest = next(iter(archives(backup_id, session)), None)
    if not newest:
        raise HTTPException(status_code=404, detail="There are no archives of this backup yet")
    if backup_engine.is_running(KIND, backup_id):
        raise HTTPException(status_code=409, detail="This backup is busy")
    backup_schedule.run_now(proxy_copy.check, backup_id, newest["name"])
    return {"status": "started"}


@router.post("/{backup_id}/proxy-copy")
def deploy_proxy_copy(backup_id: int, data: ProxyCopyIn, session: Session = Depends(get_session)):
    """Run a backup of Nginx Proxy Manager as a container on any environment Portainer manages."""
    _get(session, SshBackup, backup_id, "Machine backup")
    if not _ARCHIVE.match(data.filename):
        raise HTTPException(status_code=422, detail="Invalid archive name")
    version = (data.version or "").strip().removeprefix("v") or None
    if version and not proxy_copy.VERSION.match(version):
        raise HTTPException(status_code=422, detail="Write the version as three numbers, like 2.12.6")
    ports = {"http": data.http_port, "https": data.https_port, "admin": data.admin_port}
    if len(set(ports.values())) != 3:
        raise HTTPException(status_code=422, detail="The three ports must be different")
    _check_connection(data.connection)
    here = proxy_copy.current()
    if here and (here["connection"], here["endpoint_id"]) != (data.connection, data.endpoint_id):
        # Only one is remembered, and a forgotten copy would keep the certificates' keys on that host
        raise HTTPException(status_code=409, detail=f"There is already a copy at {here['url']}. Remove it first")
    if backup_engine.is_running(KIND, backup_id):
        raise HTTPException(status_code=409, detail="This backup is busy")
    backup_schedule.run_now(proxy_copy.deploy, backup_id, data.filename, data.connection, data.endpoint_id,
                            data.endpoint_name, ports, data.replace, version, data.passphrase)
    return {"status": "started"}


@router.post("/proxy-copy/remove")
def remove_proxy_copy():
    here = proxy_copy.current()
    if not here:
        raise HTTPException(status_code=404, detail="There is no copy of the proxy")
    if backup_engine.is_running(KIND, here["backup_id"]):
        raise HTTPException(status_code=409, detail="It's busy right now. Try again when it finishes")
    backup_schedule.run_now(proxy_copy.remove)
    return {"status": "started"}


# ── Profiles ───────────────────────────────────────────────────────────────────

def _profile(session: Session, profile_id: int, editable: bool = False) -> SshBackupProfile:
    p = _get(session, SshBackupProfile, profile_id, "Profile")
    if editable and p.builtin:
        raise HTTPException(status_code=409, detail="Built-in profiles can't be changed — duplicate it and edit the copy")
    return p


def _save_profile(session: Session, p: SshBackupProfile, data: dict) -> dict:
    try:
        spec = ssh_profiles.validate(data)
    except ssh_profiles.ProfileError as e:
        raise HTTPException(status_code=422, detail=str(e))
    clash = session.exec(select(SshBackupProfile).where(SshBackupProfile.name == spec["name"])).first()
    if clash and clash.id != p.id:
        raise HTTPException(status_code=409, detail=f"There's already a profile called {spec['name']}")
    ssh_profiles.store(p, spec)
    session.add(p)
    session.commit()
    session.refresh(p)
    return ssh_profiles.to_dict(p, ssh_profiles.used_by(session, p.id))


@router.get("/profiles")
def list_profiles(session: Session = Depends(get_session)):
    rows = session.exec(select(SshBackupProfile)).all()
    rows.sort(key=lambda p: (not p.builtin, p.name.lower()))
    return [ssh_profiles.to_dict(p, ssh_profiles.used_by(session, p.id)) for p in rows]


@router.post("/profiles")
def create_profile(data: ProfileIn, session: Session = Depends(get_session)):
    """Also how an exported profile is imported: the export's fields are a ProfileIn."""
    return _save_profile(session, SshBackupProfile(name=data.name), data.model_dump())


@router.put("/profiles/{profile_id}")
def update_profile(profile_id: int, data: ProfileIn, session: Session = Depends(get_session)):
    p = _profile(session, profile_id, editable=True)
    result = _save_profile(session, p, data.model_dump())
    # A changed variable list must still be satisfiable by every backup using the profile
    broken = []
    for b in session.exec(select(SshBackup)).all():
        if any(e.get("profile_id") == p.id for e in json.loads(b.profiles or "[]")):
            try:
                ssh_profiles.plan(b)
            except ssh_profiles.ProfileError:
                broken.append(b.name)
    result["needs_values"] = broken       # backups to open and fill the new variables in
    return result


@router.post("/profiles/{profile_id}/duplicate")
def duplicate_profile(profile_id: int, session: Session = Depends(get_session)):
    src = ssh_profiles.to_dict(_profile(session, profile_id))
    base = f"{src['name']} (copy)"
    name, n = base, 2
    while session.exec(select(SshBackupProfile).where(SshBackupProfile.name == name)).first():
        name, n = f"{base} {n}", n + 1
    return _save_profile(session, SshBackupProfile(name=name), {**src, "name": name})


@router.get("/profiles/{profile_id}/export")
def export_profile(profile_id: int, session: Session = Depends(get_session)):
    return ssh_profiles.export(_profile(session, profile_id))


@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: int, session: Session = Depends(get_session)):
    p = _profile(session, profile_id, editable=True)
    users = ssh_profiles.used_by(session, p.id)
    if users:
        raise HTTPException(status_code=409, detail=f"Used by {', '.join(users)} — remove it from those backups first")
    session.delete(p)
    session.commit()
    return {"ok": True}
