"""Nmap page: profile-based nmap scans with live output, history, comparison and device import (admin only)."""
import json
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field as PField
from sqlmodel import Session, select

from ..database import get_session
from ..models.device import Device
from ..models.nmap import NmapScan
from ..models.user import User
from ..services import nmap_runner as nr
from ..services.permissions import require_area
from ..services.config_service import read_config
from ..services.scanner import guess_device_type

router = APIRouter(prefix="/api/nmap", tags=["nmap"], dependencies=[Depends(require_area("nmap"))])
HISTORY_KEEP = 200


class ScanIn(BaseModel):
    profile: str
    targets: str = PField(min_length=1, max_length=2000)
    ports: str = PField(default="", max_length=400)
    timing: str = "aggressive"
    skip_ping: bool = False
    extra: str = PField(default="", max_length=500)


class DevicesIn(BaseModel):
    ips: list[str] = PField(min_length=1, max_length=1024)


def _get(session: Session, scan_id: int) -> NmapScan:
    scan = session.get(NmapScan, scan_id)
    if not scan:
        raise HTTPException(status_code=404, detail="Scan not found")
    return scan


def _brief(s: NmapScan) -> dict:
    return {"id": s.id, "profile": s.profile, "profile_label": nr.PROFILES.get(s.profile, {}).get("label", s.profile),
            "targets": s.targets, "args": json.loads(s.args or "[]"), "status": s.status, "requested_by": s.requested_by,
            "started_at": s.started_at, "finished_at": s.finished_at, "hosts_up": s.hosts_up, "hosts_total": s.hosts_total,
            "open_ports": s.open_ports, "summary": s.summary, "error": s.error, "has_xml": bool(s.xml)}


def _previous(session: Session, scan: NmapScan) -> Optional[NmapScan]:
    return session.exec(select(NmapScan).where(
        NmapScan.id < scan.id, NmapScan.status == "done", NmapScan.profile == scan.profile,
        NmapScan.targets == scan.targets).order_by(NmapScan.id.desc()).limit(1)).first()


@router.get("/profiles")
def get_profiles():
    sc = read_config().get("scan", {})
    return {"profiles": nr.profiles(), "timings": list(nr.TIMINGS), "default_target": sc.get("default_cidr", "")}


@router.post("/scans")
async def start_scan(data: ScanIn, user: User = Depends(require_area("nmap")), session: Session = Depends(get_session)):
    try:
        targets = nr.parse_targets(data.targets)
        args = nr.build_args(data.profile, data.ports, data.timing, data.skip_ping, data.extra)
        scan = await nr.start(data.profile, targets, args, user.username)
    except nr.NmapError as e:
        raise HTTPException(status_code=422, detail=str(e))
    # Keep the history bounded
    old = session.exec(select(NmapScan).where(NmapScan.status != "running").order_by(NmapScan.id.desc()).offset(HISTORY_KEEP)).all()
    for s in old:
        session.delete(s)
    session.commit()
    return _brief(scan)


@router.get("/scans")
def list_scans(limit: int = 100, session: Session = Depends(get_session)):
    rows = session.exec(select(NmapScan).order_by(NmapScan.id.desc()).limit(min(limit, HISTORY_KEEP))).all()
    return [_brief(s) for s in rows]


@router.get("/scans/{scan_id}")
def get_scan(scan_id: int, session: Session = Depends(get_session)):
    s = _get(session, scan_id)
    live = nr.live_log(scan_id) if s.status == "running" else None
    prev = _previous(session, s) if s.status == "done" else None
    return {**_brief(s), "log": live if live is not None else s.log,
            "hosts": json.loads(s.result) if s.result else [],
            "previous_id": prev.id if prev else None, "previous_at": prev.started_at if prev else None}


@router.post("/scans/{scan_id}/stop")
def stop_scan(scan_id: int, session: Session = Depends(get_session)):
    _get(session, scan_id)
    if not nr.cancel(scan_id):
        raise HTTPException(status_code=409, detail="That scan isn't running")
    return {"ok": True}


@router.delete("/scans/{scan_id}")
def delete_scan(scan_id: int, session: Session = Depends(get_session)):
    s = _get(session, scan_id)
    if s.status == "running":
        raise HTTPException(status_code=409, detail="Stop the scan first")
    session.delete(s)
    session.commit()
    return {"ok": True}


@router.get("/scans/{scan_id}/xml")
def scan_xml(scan_id: int, session: Session = Depends(get_session)):
    s = _get(session, scan_id)
    if not s.xml:
        raise HTTPException(status_code=404, detail="No XML saved for this scan")
    return Response(s.xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="nmap-{s.id}-{s.profile}.xml"'})


@router.get("/scans/{scan_id}/compare")
def compare(scan_id: int, session: Session = Depends(get_session)):
    s = _get(session, scan_id)
    prev = _previous(session, s)
    if not prev:
        return {"previous_id": None}
    return {"previous_id": prev.id, "previous_at": prev.started_at,
            **nr.compare(json.loads(s.result or "[]"), json.loads(prev.result or "[]"))}


@router.post("/scans/{scan_id}/devices")
def add_devices(scan_id: int, data: DevicesIn, session: Session = Depends(get_session)):
    """Add (or refresh) the chosen hosts on the Devices page."""
    s = _get(session, scan_id)
    hosts = {h["ip"]: h for h in json.loads(s.result or "[]") if h["status"] == "up"}
    added = updated = 0
    now = datetime.utcnow()
    for ip in data.ips:
        h = hosts.get(ip)
        if not h:
            continue
        open_ports = sorted({p["port"] for p in h["ports"] if p["state"] == "open" and p["proto"] == "tcp"})
        os_guess = h["os"][0]["name"] if h["os"] else None
        d = session.exec(select(Device).where(Device.ip == ip)).first()
        if not d:
            d = Device(ip=ip, first_seen=now)
            added += 1
        else:
            updated += 1
        d.mac = h["mac"] or d.mac
        d.vendor = h["vendor"] or d.vendor
        d.hostname = (h["hostnames"][0] if h["hostnames"] else None) or d.hostname
        d.os_guess = os_guess or d.os_guess
        if open_ports:
            known = set(json.loads(d.open_ports)) if d.open_ports else set()
            d.open_ports = json.dumps(sorted(known | set(open_ports)))
        if not d.device_type:
            d.device_type = guess_device_type(d.vendor, open_ports, d.os_guess)
        d.is_online, d.last_seen = True, now
        session.add(d)
    session.commit()
    return {"added": added, "updated": updated}
