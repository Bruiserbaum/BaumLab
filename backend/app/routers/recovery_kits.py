"""Recovery kits (Backups → Recovery kits) and the recovery passphrase that encrypts them."""
import asyncio
import json
import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..database import get_session
from ..models.backup import BackupDestination, RecoveryKit
from ..models.portainer import ContainerSnapshot
from ..models.user import User
from ..models.vault import VaultAudit
from ..services import backup_engine, backup_schedule, baumlab_kit, baumlab_test_copy, recovery_crypto, recovery_kits, unifi_backup, vault_backup
from ..services.auth import require_admin
from ..services.config_service import read_config

router = APIRouter(prefix="/api/backups", tags=["recovery-kits"], dependencies=[Depends(require_admin)])

_ARCHIVE = re.compile(r"^kit_[^/\\]+\.tar\.gz(\.enc)?$")
_STACK_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")     # what compose accepts as a project name


def _get(session: Session, model, item_id: int, what: str):
    item = session.get(model, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return item


def _check_connection(name: str):
    if not any(c.get("name") == name for c in read_config().get("portainer", {}).get("connections", [])):
        raise HTTPException(status_code=422, detail=f"Portainer connection '{name}' not found")


# ── Recovery passphrase ────────────────────────────────────────────────────────

class PassphraseIn(BaseModel):
    passphrase: str


@router.get("/passphrase")
def passphrase_status():
    return recovery_crypto.status()


@router.put("/passphrase")
def set_passphrase(data: PassphraseIn, user: User = Depends(require_admin), session: Session = Depends(get_session)):
    try:
        recovery_crypto.set_passphrase(data.passphrase)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    session.add(VaultAudit(entry_title="Recovery kit passphrase", actor=user.username, action="update"))
    session.commit()
    return recovery_crypto.status()


# ── Where kits can come from ───────────────────────────────────────────────────

@router.get("/kits/sources")
def sources(session: Session = Depends(get_session)):
    """Portainer connections and their environments (as seen by the Docker page's polling)."""
    envs: dict[str, dict] = {}
    for snap in session.exec(select(ContainerSnapshot)).all():
        envs.setdefault(snap.connection_name, {})[snap.endpoint_id] = snap.endpoint_name or f"Environment {snap.endpoint_id}"
    return [{"connection": c["name"],
             "endpoints": [{"id": i, "name": n} for i, n in sorted(envs.get(c["name"], {}).items())]}
            for c in read_config().get("portainer", {}).get("connections", [])]


@router.get("/kits/discover")
def discover(connection: str, endpoint_id: int):
    _check_connection(connection)
    try:
        return recovery_kits.describe(connection, endpoint_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Portainer: {e}")


# ── Kits ───────────────────────────────────────────────────────────────────────

class KitIn(BaseModel):
    name: str
    connection: str
    endpoint_id: int
    endpoint_name: str = ""
    project: Optional[str] = None
    containers: list[str] = []
    exclude_mounts: list[str] = []
    dump_databases: bool = True
    stop_during_backup: bool = False
    cold_copy_fallback: bool = True
    destination_id: int
    schedule_cron: Optional[str] = "30 3 * * *"
    retention_days: int = 30
    enabled: bool = True
    service_ids: list[int] = []


def _kit_dict(k: RecoveryKit) -> dict:
    return {
        "id": k.id, "name": k.name, "connection": k.connection, "endpoint_id": k.endpoint_id,
        "endpoint_name": k.endpoint_name, "project": k.project, "containers": json.loads(k.containers or "[]"),
        "exclude_mounts": json.loads(k.exclude_mounts or "[]"), "dump_databases": k.dump_databases,
        "stop_during_backup": k.stop_during_backup, "cold_copy_fallback": k.cold_copy_fallback,
        "last_verified_at": k.last_verified_at, "last_verify_status": k.last_verify_status,
        "last_verify_message": k.last_verify_message, "destination_id": k.destination_id,
        "schedule_cron": k.schedule_cron, "retention_days": k.retention_days, "enabled": k.enabled,
        "service_ids": json.loads(k.service_ids or "[]"), "last_run_at": k.last_run_at,
        "last_run_status": k.last_run_status, "last_success_at": k.last_success_at,
        "next_run": backup_schedule.next_run("kit", k.id), "running": backup_engine.is_running("kit", k.id),
        "freshness": backup_schedule.freshness(k.enabled, k.schedule_cron, k.last_run_status, k.last_success_at),
    }


def _apply(k: RecoveryKit, data: KitIn, session: Session):
    _check_connection(data.connection)
    _get(session, BackupDestination, data.destination_id, "Destination")
    if data.schedule_cron:
        try:
            backup_schedule.parse_cron(data.schedule_cron)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    if not data.project and not data.containers:
        raise HTTPException(status_code=422, detail="Pick a stack or at least one container")
    k.name, k.connection, k.endpoint_id, k.endpoint_name = data.name.strip(), data.connection, data.endpoint_id, data.endpoint_name
    k.project = data.project or None
    k.containers = json.dumps([] if data.project else data.containers)
    k.exclude_mounts, k.dump_databases = json.dumps(data.exclude_mounts), data.dump_databases
    k.stop_during_backup, k.destination_id = data.stop_during_backup, data.destination_id
    k.cold_copy_fallback = data.cold_copy_fallback
    k.schedule_cron, k.retention_days, k.enabled = data.schedule_cron or None, data.retention_days, data.enabled
    k.service_ids = json.dumps(data.service_ids)


@router.get("/kits")
def list_kits(session: Session = Depends(get_session)):
    return [_kit_dict(k) for k in session.exec(select(RecoveryKit).order_by(RecoveryKit.name)).all()]


@router.post("/kits")
def create_kit(data: KitIn, session: Session = Depends(get_session)):
    k = RecoveryKit(name=data.name, connection=data.connection, endpoint_id=data.endpoint_id,
                    destination_id=data.destination_id)
    _apply(k, data, session)
    session.add(k)
    session.commit()
    session.refresh(k)
    backup_schedule.schedule_kit(k)
    return _kit_dict(k)


@router.put("/kits/{kit_id}")
def update_kit(kit_id: int, data: KitIn, session: Session = Depends(get_session)):
    k = _get(session, RecoveryKit, kit_id, "Recovery kit")
    _apply(k, data, session)
    session.add(k)
    session.commit()
    session.refresh(k)
    backup_schedule.schedule_kit(k)
    return _kit_dict(k)


@router.delete("/kits/{kit_id}")
def delete_kit(kit_id: int, session: Session = Depends(get_session)):
    k = _get(session, RecoveryKit, kit_id, "Recovery kit")
    backup_schedule.unschedule("kit", kit_id)
    session.delete(k)
    session.commit()
    return {"ok": True}


@router.post("/kits/{kit_id}/run")
def run_kit(kit_id: int, session: Session = Depends(get_session)):
    _get(session, RecoveryKit, kit_id, "Recovery kit")
    if backup_engine.is_running("kit", kit_id):
        raise HTTPException(status_code=409, detail="This kit is already running")
    if not recovery_crypto.status()["set"]:
        raise HTTPException(status_code=422, detail="Set a recovery passphrase first")
    backup_schedule.run_now(recovery_kits.run_kit_backup, kit_id)
    return {"status": "started"}


@router.post("/kits/{kit_id}/verify")
def verify_kit(kit_id: int, session: Session = Depends(get_session)):
    """Download the newest kit and check it end to end (nothing on any host is touched)."""
    _get(session, RecoveryKit, kit_id, "Recovery kit")
    if backup_engine.is_running("kit", kit_id):
        raise HTTPException(status_code=409, detail="This kit is busy")
    backup_schedule.run_now(recovery_kits.run_kit_verify, kit_id)
    return {"status": "started"}


@router.get("/kits/{kit_id}/archives")
def kit_archives(kit_id: int, session: Session = Depends(get_session)):
    k = _get(session, RecoveryKit, kit_id, "Recovery kit")
    try:
        return recovery_kits.list_kit_archives(k, _get(session, BackupDestination, k.destination_id, "Destination"))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


class KitRestoreIn(BaseModel):
    filename: str
    connection: str
    endpoint_id: int
    stack_name: str
    restore_data: bool = True
    deploy: bool = True
    import_databases: bool = True
    replace_existing: bool = False
    passphrase: Optional[str] = None           # only needed if the kit was sealed with an older passphrase


@router.post("/kits/{kit_id}/restore")
def restore_kit(kit_id: int, data: KitRestoreIn, session: Session = Depends(get_session)):
    _get(session, RecoveryKit, kit_id, "Recovery kit")
    if not _ARCHIVE.match(data.filename):
        raise HTTPException(status_code=422, detail="Invalid archive name")
    if not _STACK_NAME.match(data.stack_name):
        raise HTTPException(status_code=422, detail="Stack name: lowercase letters, digits, - and _ only")
    _check_connection(data.connection)
    if backup_engine.is_running("kit", kit_id):
        raise HTTPException(status_code=409, detail="This kit is busy")
    backup_schedule.run_now(recovery_kits.run_kit_restore, kit_id, data.filename, data.connection, data.endpoint_id,
                            data.stack_name, data.restore_data, data.deploy, data.import_databases,
                            data.replace_existing, data.passphrase)
    return {"status": "started"}


# ── Vault backup ───────────────────────────────────────────────────────────────

class VaultBackupIn(BaseModel):
    destination_id: Optional[int] = None
    schedule_cron: Optional[str] = "15 3 * * *"
    retention_days: int = 90
    enabled: bool = False


class VaultRestoreIn(BaseModel):
    filename: str
    passphrase: Optional[str] = None


def _vault_status() -> dict:
    t = vault_backup.target()
    return {**vault_backup.settings(), "last_run_at": t.last_run_at, "last_run_status": t.last_run_status,
            "last_success_at": t.last_success_at, "next_run": backup_schedule.next_run("vault", 0),
            "running": backup_engine.is_running("vault", 0),
            "freshness": backup_schedule.freshness(t.enabled, t.schedule_cron, t.last_run_status, t.last_success_at)}


@router.get("/vault-backup")
def vault_backup_status():
    return _vault_status()


@router.put("/vault-backup")
def save_vault_backup(data: VaultBackupIn, session: Session = Depends(get_session)):
    if data.destination_id is not None:
        _get(session, BackupDestination, data.destination_id, "Destination")
    if data.enabled and data.destination_id is None:
        raise HTTPException(status_code=422, detail="Choose a destination")
    if data.schedule_cron:
        try:
            backup_schedule.parse_cron(data.schedule_cron)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    vault_backup.save_settings({**data.model_dump(), "schedule_cron": data.schedule_cron or None})
    backup_schedule.schedule_vault()
    return _vault_status()


@router.post("/vault-backup/run")
def run_vault_backup():
    if backup_engine.is_running("vault", 0):
        raise HTTPException(status_code=409, detail="The vault backup is already running")
    if not recovery_crypto.status()["set"]:
        raise HTTPException(status_code=422, detail="Set a recovery passphrase first")
    if not vault_backup.settings()["destination_id"]:
        raise HTTPException(status_code=422, detail="Choose a destination and save first")
    backup_schedule.run_now(vault_backup.run_vault_backup)
    return {"status": "started"}


@router.post("/vault-backup/download")
def download_vault_backup(user: User = Depends(require_admin)):
    """The whole vault sealed with the recovery passphrase, as a file — POST so it's never cached."""
    try:
        text, _count = vault_backup.sealed_export(user.username)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    filename = f"baumlab-vault-{datetime.utcnow():%Y%m%d-%H%M}.enc"
    return PlainTextResponse(text, media_type="application/json",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/vault-backup/archives")
def vault_backup_archives():
    try:
        return vault_backup.list_archives()
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/vault-backup/restore")
def restore_vault_backup(data: VaultRestoreIn, user: User = Depends(require_admin)):
    if not re.match(r"^vault_[^/\\]+\.tar\.gz$", data.filename):
        raise HTTPException(status_code=422, detail="Invalid archive name")
    try:
        return vault_backup.restore_archive(data.filename, data.passphrase, user.username)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/vault-backup/import")
async def import_vault_backup(file: UploadFile = File(...), passphrase: str = Form(""), user: User = Depends(require_admin)):
    """Restore from a downloaded .enc file (e.g. into a fresh BaumLab)."""
    raw = await file.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large")
    try:
        return await asyncio.to_thread(vault_backup.restore_text, raw.decode("utf-8"), passphrase or None, user.username)
    except (ValueError, UnicodeDecodeError, KeyError) as e:
        raise HTTPException(status_code=422, detail=str(e))


# ── BaumLab's own kit ──────────────────────────────────────────────────────────
# Made, checked and deployed as a test copy here. Bringing the real one back is restore.sh's job: by the time
# that's needed there is no BaumLab to click in

class BaumlabKitIn(BaseModel):
    destination_id: Optional[int] = None
    schedule_cron: Optional[str] = "45 3 * * *"
    retention_days: int = Field(30, ge=0)
    enabled: bool = False


def _baumlab_kit_status() -> dict:
    t, check = baumlab_kit.target(), baumlab_kit.last_verify()
    copy_run = max((r for r in (vault_backup.last_runs("baumlab", kind)[0] for kind in ("restore", "remove")) if r),
                   key=lambda r: r.id, default=None)
    return {**baumlab_kit.settings(), "last_run_at": t.last_run_at, "last_run_status": t.last_run_status,
            "last_success_at": t.last_success_at, "next_run": backup_schedule.next_run("baumlab", 0),
            "running": backup_engine.is_running("baumlab", 0), "repo_url": baumlab_kit.repo_url(),
            "last_verified_at": check.completed_at if check else None,
            "last_verify_status": check.status if check else None,
            "last_verify_message": check.error if check else None,
            "test_copy": baumlab_test_copy.current(),
            "test_copy_run": {"type": copy_run.run_type, "status": copy_run.status, "error": copy_run.error,
                              "at": copy_run.completed_at} if copy_run else None,
            "freshness": backup_schedule.freshness(t.enabled, t.schedule_cron, t.last_run_status, t.last_success_at)}


def _start_baumlab_kit(func, *args):
    if backup_engine.is_running("baumlab", 0):
        raise HTTPException(status_code=409, detail="BaumLab's own kit is busy")
    if not recovery_crypto.status()["set"]:
        raise HTTPException(status_code=422, detail="Set a recovery passphrase first")
    if not baumlab_kit.settings()["destination_id"]:
        raise HTTPException(status_code=422, detail="Choose a destination and save first")
    backup_schedule.run_now(func, *args)
    return {"status": "started"}


@router.get("/baumlab-kit")
def baumlab_kit_status():
    return _baumlab_kit_status()


@router.put("/baumlab-kit")
def save_baumlab_kit(data: BaumlabKitIn, session: Session = Depends(get_session)):
    if data.destination_id is not None:
        _get(session, BackupDestination, data.destination_id, "Destination")
    if data.enabled and data.destination_id is None:
        raise HTTPException(status_code=422, detail="Choose a destination")
    if data.schedule_cron:
        try:
            backup_schedule.parse_cron(data.schedule_cron)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    baumlab_kit.save_settings({**data.model_dump(), "schedule_cron": data.schedule_cron or None})
    backup_schedule.schedule_baumlab()
    return _baumlab_kit_status()


@router.post("/baumlab-kit/run")
def run_baumlab_kit():
    return _start_baumlab_kit(baumlab_kit.run_backup)


@router.post("/baumlab-kit/verify")
def verify_baumlab_kit():
    return _start_baumlab_kit(baumlab_kit.run_verify)


@router.get("/baumlab-kit/archives")
def baumlab_kit_archives():
    try:
        return baumlab_kit.list_archives()
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


class TestCopyIn(BaseModel):
    filename: str
    connection: str
    endpoint_id: int
    endpoint_name: str = ""
    port: int = Field(3100, ge=1, le=65535)
    replace: bool = False
    passphrase: Optional[str] = None           # only needed if the kit was made with an older passphrase


@router.post("/baumlab-kit/test-copy")
def deploy_test_copy(data: TestCopyIn, user: User = Depends(require_admin)):
    """Deploy a paused copy of BaumLab from one of its kits on any environment Portainer manages."""
    if not re.match(r"^baumlab_[^/\\]+\.tar\.gz\.enc$", data.filename):
        raise HTTPException(status_code=422, detail="Invalid archive name")
    _check_connection(data.connection)
    here = baumlab_test_copy.current()
    if here and (here["connection"], here["endpoint_id"]) != (data.connection, data.endpoint_id):
        # Only one is remembered, and a forgotten copy would keep every credential on that host
        raise HTTPException(status_code=409, detail=f"There is already a test copy at {here['url']}. Remove it first")
    return _start_baumlab_kit(baumlab_test_copy.deploy, data.filename, data.connection, data.endpoint_id,
                              data.endpoint_name, data.port, data.replace, data.passphrase, user.username)


@router.post("/baumlab-kit/test-copy/remove")
def remove_test_copy():
    if not baumlab_test_copy.current():
        raise HTTPException(status_code=404, detail="There is no test copy")
    return _start_baumlab_kit(baumlab_test_copy.remove)


# ── UniFi console ──────────────────────────────────────────────────────────────

class UnifiBackupIn(BaseModel):
    destination_id: Optional[int] = None
    schedule_cron: Optional[str] = "20 3 * * *"
    retention_days: int = Field(90, ge=0)
    enabled: bool = False


class UnifiDownloadIn(BaseModel):
    filename: str
    passphrase: Optional[str] = None           # only needed if it was made with an older passphrase


def _unifi_status() -> dict:
    t = unifi_backup.target()
    return {**unifi_backup.settings(), "last_run_at": t.last_run_at, "last_run_status": t.last_run_status,
            "last_success_at": t.last_success_at, "next_run": backup_schedule.next_run("unifi", 0),
            "running": backup_engine.is_running("unifi", 0), "configured": unifi_backup.configured(),
            "freshness": backup_schedule.freshness(t.enabled, t.schedule_cron, t.last_run_status, t.last_success_at)}


@router.get("/unifi-backup")
def unifi_backup_status():
    return _unifi_status()


@router.put("/unifi-backup")
def save_unifi_backup(data: UnifiBackupIn, session: Session = Depends(get_session)):
    if data.destination_id is not None:
        _get(session, BackupDestination, data.destination_id, "Destination")
    if data.enabled and data.destination_id is None:
        raise HTTPException(status_code=422, detail="Choose a destination")
    if data.schedule_cron:
        try:
            backup_schedule.parse_cron(data.schedule_cron)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    unifi_backup.save_settings({**data.model_dump(), "schedule_cron": data.schedule_cron or None})
    backup_schedule.schedule_unifi()
    return _unifi_status()


@router.post("/unifi-backup/run")
def run_unifi_backup():
    if backup_engine.is_running("unifi", 0):
        raise HTTPException(status_code=409, detail="The UniFi backup is already running")
    if not recovery_crypto.status()["set"]:
        raise HTTPException(status_code=422, detail="Set a recovery passphrase first")
    if not unifi_backup.configured():
        raise HTTPException(status_code=422, detail="Connect UniFi first (Settings → UniFi)")
    if not unifi_backup.settings()["destination_id"]:
        raise HTTPException(status_code=422, detail="Choose a destination and save first")
    backup_schedule.run_now(unifi_backup.run_backup)
    return {"status": "started"}


@router.get("/unifi-backup/archives")
def unifi_backup_archives():
    try:
        return unifi_backup.list_archives()
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/unifi-backup/download")
def download_unifi_backup(data: UnifiDownloadIn):
    """The decrypted .unf, ready to upload to a console — POST so it's never cached."""
    if not re.match(r"^unifi_[^/\\]+\.tar\.gz\.enc$", data.filename):
        raise HTTPException(status_code=422, detail="Invalid archive name")
    try:
        name, content = unifi_backup.fetch(data.filename, data.passphrase)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    return Response(content, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
