import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..services import housekeeping, integrity, log_collector, sysinfo
from ..services.auth import require_admin
from ..services.config_service import read_config, write_config
from ..services.syslog_listener import DEFAULT_LIMITS, DEFAULT_RETENTION_DAYS, limits, retention_days

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_admin)])


@router.get("/integrity")
async def get_integrity():
    results = integrity.last_results()
    if results["ran_at"] is None:
        await asyncio.to_thread(integrity.run_checks)
    return integrity.last_results()


@router.post("/integrity/run")
async def run_integrity():
    await asyncio.to_thread(integrity.run_checks)
    return integrity.last_results()


class LogSettingsIn(BaseModel):
    collect: bool = True
    containers: list[str] = []          # empty = BaumLab's own stack
    keep_access_logs: bool = False
    max_network: int = DEFAULT_LIMITS["network"]
    max_container: int = DEFAULT_LIMITS["container"]
    max_audit: int = DEFAULT_LIMITS["audit"]
    retention_days: int = DEFAULT_RETENTION_DAYS


@router.get("/logs")
def get_log_settings():
    return {**log_collector.settings(), **{f"max_{k}": v for k, v in limits().items()},
            "retention_days": retention_days(),
            "status": log_collector.status()}


@router.put("/logs")
def save_log_settings(data: LogSettingsIn):
    cfg = read_config()
    cfg["logs"] = {
        "collect": data.collect,
        "containers": sorted(set(c.strip() for c in data.containers if c.strip())),
        "keep_access_logs": data.keep_access_logs,
        "max_network": max(1000, data.max_network),
        "max_container": max(1000, data.max_container),
        "max_audit": max(1000, data.max_audit),
        "retention_days": min(365, max(1, data.retention_days)),
    }
    write_config(cfg)
    return get_log_settings()


@router.get("/containers")
def containers():
    """Running container names, for picking which logs to collect."""
    try:
        import docker
        return sorted(c.name for c in docker.from_env(timeout=10).containers.list())
    except Exception:
        return []


# ── Utilization (System page) ──────────────────────────────────────────────────

_last_manual = {"at": 0.0}


@router.get("/usage")
async def usage(refresh: bool = False):
    """Latest reading of the machine, its containers and filesystems (sampled every minute)."""
    import time
    snap = sysinfo.latest()
    # A manual refresh at most every 10 s: each reading asks Docker for every container's stats
    if not snap or (refresh and time.monotonic() - _last_manual["at"] > 10):
        _last_manual["at"] = time.monotonic()
        snap = await asyncio.to_thread(sysinfo.sample, False)
    return snap


@router.get("/usage/history")
async def usage_history(hours: int = 24):
    return await asyncio.to_thread(sysinfo.history, min(max(hours, 1), 24 * 7))


@router.get("/storage")
async def storage(refresh: bool = False):
    """Database tables, data folders and Docker's images / volumes (cached 10 minutes)."""
    return await asyncio.to_thread(sysinfo.storage, refresh)


@router.post("/storage/compact")
async def compact():
    try:
        return await asyncio.to_thread(sysinfo.compact)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))


class RetentionIn(BaseModel):
    monitor_results_days: int = housekeeping.DEFAULTS["monitor_results_days"]
    alert_log_days: int = housekeeping.DEFAULTS["alert_log_days"]
    terminal_sessions_days: int = housekeeping.DEFAULTS["terminal_sessions_days"]
    backup_runs_days: int = housekeeping.DEFAULTS["backup_runs_days"]
    system_samples_days: int = housekeeping.DEFAULTS["system_samples_days"]


@router.get("/retention")
def get_retention():
    return {**housekeeping.settings(), "last": housekeeping.last()}


@router.put("/retention")
def save_retention(data: RetentionIn):
    cfg = read_config()
    cfg["retention"] = {k: min(3650, max(1, v)) for k, v in data.model_dump().items()}
    write_config(cfg)
    return get_retention()


@router.post("/retention/run")
async def run_retention():
    return await asyncio.to_thread(housekeeping.run)
