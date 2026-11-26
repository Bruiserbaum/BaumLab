"""Rack view: physical racks, the gear mounted in them, and port-to-port patch cables.

The whole rack layout is loaded and saved as one document (GET / PUT /api/racks):
the browser sends everything it has, the server checks it and replaces what is stored.
"""
import json
import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field as PField
from sqlalchemy import func
from sqlmodel import Session, select

from ..database import get_session
from ..models.device import Device
from ..models.monitor import MonitorResult, MonitorTarget
from ..models.rack import Rack, RackCable, RackMount
from ..services.auth import get_current_user

router = APIRouter(prefix="/api/racks", tags=["racks"], dependencies=[Depends(get_current_user)])

RACK_COLUMNS = 12
MAX_RACK_U = 48
PATCH_PANEL_PORT_CABLES = 2  # a panel port is a pass-through: one run lands on the back, one on the front
_ID = r"^[A-Za-z0-9_-]{1,64}$"
_COLOR = re.compile(r"^#[0-9a-fA-F]{3,8}$")


# ── Wire shapes ──────────────────────────────────────────────────────────────

class PortIn(BaseModel):
    id: str = PField(pattern=_ID)
    label: str = PField(default="", max_length=40)
    type: str = PField(default="rj45", pattern=r"^(rj45|sfp|sfp\+)$")
    x: float = PField(ge=0, le=1)
    y: float = PField(ge=0, le=1)


class RackIn(BaseModel):
    id: str = PField(pattern=_ID)
    name: str = PField(min_length=1, max_length=80)
    location: Optional[str] = PField(default=None, max_length=120)
    u_height: int = PField(ge=1, le=MAX_RACK_U)
    width_standard: str = PField(default="19", pattern=r"^(19|10)$")
    numbering: str = PField(default="bottom-up", pattern=r"^(bottom-up|top-down)$")
    style: dict = {}
    pos_x: float = 0
    pos_y: float = 0


class MountIn(BaseModel):
    id: str = PField(pattern=_ID)
    rack_id: str
    device_id: Optional[int] = None
    label: str = PField(default="", max_length=80)
    u_start: int = PField(ge=1, le=MAX_RACK_U)
    u_height: int = PField(ge=1, le=MAX_RACK_U)
    col_start: int = PField(ge=0, lt=RACK_COLUMNS)
    col_span: int = PField(ge=1, le=RACK_COLUMNS)
    faceplate_id: str = PField(pattern=_ID)
    color: Optional[str] = None
    text_color: Optional[str] = None
    bay_color: Optional[str] = None
    status: str = PField(default="auto", pattern=r"^(auto|online|offline|unknown)$")
    port_visibility: str = PField(default="auto", pattern=r"^(auto|always|hover)$")
    ports: list[PortIn] = PField(default_factory=list, max_length=128)
    notes: Optional[str] = PField(default=None, max_length=2000)


class CableIn(BaseModel):
    id: str = PField(pattern=_ID)
    from_mount_id: str
    from_port_id: str
    to_mount_id: str
    to_port_id: str
    type: str = PField(default="ethernet", pattern=r"^(ethernet|fiber)$")
    color: str = "#39d353"
    label: Optional[str] = PField(default=None, max_length=80)
    label_visible: bool = False
    notes: Optional[str] = PField(default=None, max_length=2000)


class RackState(BaseModel):
    racks: list[RackIn] = PField(default_factory=list, max_length=100)
    mounts: list[MountIn] = PField(default_factory=list, max_length=5000)
    cables: list[CableIn] = PField(default_factory=list, max_length=10000)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _loads(raw, fallback):
    try:
        return json.loads(raw) if raw else fallback
    except (TypeError, ValueError):
        return fallback


def _color(value: Optional[str]) -> Optional[str]:
    return value if value and _COLOR.match(value) else None


def _rack_out(r: Rack) -> dict:
    return {"id": r.id, "name": r.name, "location": r.location, "u_height": r.u_height,
            "width_standard": r.width_standard, "numbering": r.numbering,
            "style": _loads(r.style, {}), "pos_x": r.pos_x, "pos_y": r.pos_y}


def _mount_out(m: RackMount) -> dict:
    return {"id": m.id, "rack_id": m.rack_id, "device_id": m.device_id, "label": m.label,
            "u_start": m.u_start, "u_height": m.u_height, "col_start": m.col_start, "col_span": m.col_span,
            "faceplate_id": m.faceplate_id, "color": m.color, "text_color": m.text_color,
            "bay_color": m.bay_color, "status": m.status, "port_visibility": m.port_visibility,
            "ports": _loads(m.ports, []), "notes": m.notes}


def _cable_out(c: RackCable) -> dict:
    return {"id": c.id, "from_mount_id": c.from_mount_id, "from_port_id": c.from_port_id,
            "to_mount_id": c.to_mount_id, "to_port_id": c.to_port_id, "type": c.type, "color": c.color,
            "label": c.label, "label_visible": c.label_visible, "notes": c.notes}


def device_label(d: Device) -> str:
    return d.label or d.hostname or d.ip or d.mac or f"Device {d.id}"


def device_statuses(session: Session, devices: list[Device]) -> dict[int, str]:
    """Live state per device: its monitors win (any down = offline), else the last scan."""
    latest_ids = select(func.max(MonitorResult.id)).group_by(MonitorResult.target_id)
    latest = {r.target_id: r.is_up for r in session.exec(select(MonitorResult).where(MonitorResult.id.in_(latest_ids))).all()}
    by_host: dict[str, list[bool]] = {}
    for t in session.exec(select(MonitorTarget).where(MonitorTarget.enabled == True)).all():  # noqa: E712
        if t.id in latest:
            by_host.setdefault(t.host.strip().lower(), []).append(latest[t.id])

    out = {}
    for d in devices:
        results = []
        for host in (d.ip, d.hostname):
            if host:
                results += by_host.get(host.strip().lower(), [])
        if results:
            out[d.id] = "online" if all(results) else "offline"
        else:
            out[d.id] = "online" if d.is_online else "offline"
    return out


def _validate(state: RackState) -> None:
    def bad(msg: str):
        raise HTTPException(status_code=422, detail=msg)

    racks = {r.id: r for r in state.racks}
    if len(racks) != len(state.racks):
        bad("Two racks share an id")

    mounts: dict[str, MountIn] = {}
    for m in state.mounts:
        if m.id in mounts:
            bad("Two mounts share an id")
        rack = racks.get(m.rack_id)
        if not rack:
            bad(f"“{m.label}” is mounted in a rack that is not in the layout")
        if m.u_start + m.u_height - 1 > rack.u_height:
            bad(f"“{m.label}” sticks out above the top of {rack.name}")
        if m.col_start + m.col_span > RACK_COLUMNS:
            bad(f"“{m.label}” is wider than the rack")
        if len({p.id for p in m.ports}) != len(m.ports):
            bad(f"“{m.label}” has two ports with the same id")
        mounts[m.id] = m

    # No two mounts may share a U and a column
    per_rack: dict[str, list[MountIn]] = {}
    for m in state.mounts:
        per_rack.setdefault(m.rack_id, []).append(m)
    for rack_id, items in per_rack.items():
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if (a.u_start < b.u_start + b.u_height and b.u_start < a.u_start + a.u_height
                        and a.col_start < b.col_start + b.col_span and b.col_start < a.col_start + a.col_span):
                    bad(f"“{a.label}” and “{b.label}” overlap in {racks[rack_id].name}")

    seen_ids = set()
    use: dict[tuple[str, str], int] = {}
    for c in state.cables:
        if c.id in seen_ids:
            bad("Two cables share an id")
        seen_ids.add(c.id)
        for mount_id, port_id in ((c.from_mount_id, c.from_port_id), (c.to_mount_id, c.to_port_id)):
            m = mounts.get(mount_id)
            if not m or port_id not in {p.id for p in m.ports}:
                bad("A cable ends on a port that no longer exists")
            key = (mount_id, port_id)
            use[key] = use.get(key, 0) + 1
            limit = PATCH_PANEL_PORT_CABLES if m.faceplate_id.startswith("patch-") else 1
            if use[key] > limit:
                bad(f"A port on “{m.label}” has more cables than it can take")
        if (c.from_mount_id, c.from_port_id) == (c.to_mount_id, c.to_port_id):
            bad("A cable cannot start and end on the same port")


# ── Routes ───────────────────────────────────────────────────────────────────

@router.get("")
def get_layout(session: Session = Depends(get_session)):
    racks = session.exec(select(Rack).order_by(Rack.sort_order)).all()
    return {
        "racks": [_rack_out(r) for r in racks],
        "mounts": [_mount_out(m) for m in session.exec(select(RackMount)).all()],
        "cables": [_cable_out(c) for c in session.exec(select(RackCable)).all()],
    }


@router.put("")
def save_layout(state: RackState, session: Session = Depends(get_session)):
    _validate(state)
    known_devices = {d for d in session.exec(select(Device.id)).all()}

    for model in (RackCable, RackMount, Rack):
        for row in session.exec(select(model)).all():
            session.delete(row)
    session.flush()

    now = datetime.utcnow()
    for i, r in enumerate(state.racks):
        style = {k: v for k, v in (r.style or {}).items() if k in ("frame", "rail", "interior", "show_numbers", "enclosed")}
        for k in ("frame", "rail", "interior"):
            if k in style and not _color(style[k]):
                style.pop(k)
        session.add(Rack(id=r.id, name=r.name.strip(), location=(r.location or "").strip() or None,
                         u_height=r.u_height, width_standard=r.width_standard, numbering=r.numbering,
                         style=json.dumps(style), pos_x=r.pos_x, pos_y=r.pos_y, sort_order=i, updated_at=now))
    session.flush()
    for m in state.mounts:
        session.add(RackMount(
            id=m.id, rack_id=m.rack_id, device_id=m.device_id if m.device_id in known_devices else None,
            label=m.label.strip() or "Unnamed", u_start=m.u_start, u_height=m.u_height,
            col_start=m.col_start, col_span=m.col_span, faceplate_id=m.faceplate_id,
            color=_color(m.color), text_color=_color(m.text_color), bay_color=_color(m.bay_color),
            status=m.status, port_visibility=m.port_visibility,
            ports=json.dumps([p.model_dump() for p in m.ports]), notes=m.notes))
    session.flush()
    for c in state.cables:
        session.add(RackCable(
            id=c.id, from_mount_id=c.from_mount_id, from_port_id=c.from_port_id,
            to_mount_id=c.to_mount_id, to_port_id=c.to_port_id, type=c.type,
            color=_color(c.color) or ("#f0a500" if c.type == "fiber" else "#39d353"),
            label=(c.label or "").strip() or None, label_visible=c.label_visible, notes=c.notes))
    session.commit()
    return get_layout(session)


@router.get("/inventory")
def inventory(session: Session = Depends(get_session)):
    """Every discovered device, its live status, and where it is racked (if anywhere)."""
    devices = session.exec(select(Device).order_by(Device.ip)).all()
    status = device_statuses(session, devices)
    racked: dict[int, list[str]] = {}
    for m in session.exec(select(RackMount).where(RackMount.device_id != None)).all():  # noqa: E711
        racked.setdefault(m.device_id, []).append(m.id)
    return [{
        "id": d.id, "label": device_label(d), "ip": d.ip, "mac": d.mac, "hostname": d.hostname,
        "vendor": d.vendor, "device_type": d.device_type, "os_guess": d.os_guess,
        "status": status.get(d.id, "unknown"), "racked": racked.get(d.id, []),
        "last_seen": d.last_seen.isoformat() if d.last_seen else None,
    } for d in devices]


@router.get("/unifi-links")
async def unifi_links(session: Session = Depends(get_session)):
    """Wired links UniFi knows about (client → switch port, device uplinks), resolved to BaumLab devices.

    Returns [{a, a_port, b, b_port}] where a/b are Device ids and the ports are switch port
    numbers when UniFi reports them (None for the client's own NIC).
    """
    from .unifi import _get_client  # 503s with "UniFi not configured" when unset

    client = _get_client()
    try:
        clients = await client.get_clients()
        infra = await client.get_devices()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Could not read UniFi: {e}")
    finally:
        await client.close()

    devices = session.exec(select(Device)).all()
    by_mac = {d.mac.lower(): d.id for d in devices if d.mac}
    by_ip = {d.ip: d.id for d in devices if d.ip}
    infra_by_mac = {(u.get("mac") or "").lower(): u for u in infra}

    def resolve(mac: Optional[str], ip: Optional[str] = None) -> Optional[int]:
        mac = (mac or "").lower()
        if mac in by_mac:
            return by_mac[mac]
        if not ip and mac in infra_by_mac:
            ip = infra_by_mac[mac].get("ip")
        return by_ip.get(ip) if ip else None

    links, seen = [], set()

    def add(a, a_port, b, b_port):
        if a is None or b is None or a == b:
            return
        key = tuple(sorted((a, b)))
        if key in seen:
            return
        seen.add(key)
        links.append({"a": a, "a_port": a_port, "b": b, "b_port": b_port})

    for c in clients:
        if c.get("is_wired") and c.get("sw_mac"):
            add(resolve(c.get("sw_mac")), c.get("sw_port"), resolve(c.get("mac"), c.get("ip")), None)
    for u in infra:
        up = u.get("uplink") or {}
        if up.get("uplink_mac") and up.get("type", "wire") == "wire":
            add(resolve(up.get("uplink_mac")), up.get("uplink_remote_port"),
                resolve(u.get("mac"), u.get("ip")), up.get("port_idx"))
    return links
